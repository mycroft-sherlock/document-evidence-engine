"""Local deterministic PDF evidence engine (no network, no LLM)."""
from __future__ import annotations
import hashlib, json, re, unicodedata, datetime, decimal
from collections import defaultdict
from pathlib import Path

VERSION="0.4.0"
LIMIT_FILES=500
LIMIT_BYTES=32*1024*1024
LIMIT_PAGES=10000
LIMIT_FILE_PAGES=250
LIMIT_PAGE_CHARS=200000
LIMIT_TOTAL_CHARS=30_000_000
LIMIT_CLAIMS=100000
KINDS={"amount","date","identifier","version","text"}
CURRENCIES={"USD","CNY","EUR","GBP","JPY","HKD","CAD","AUD","CHF","SGD"}
def sha(data:bytes)->str: return hashlib.sha256(data).hexdigest()
def norm(s:str)->str: return unicodedata.normalize("NFKC",s).strip()
def folded(s:str)->str: return " ".join(norm(s).split()).casefold()
def key(s:str)->str: return folded(s)
def json_dump(obj)->str: return json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=False)
def require(ok,msg):
    if not ok: raise ValueError(msg)
def validate_rules(obj):
    require(type(obj) is dict and set(obj)=={"schema","record_labels","fields"} and type(obj["schema"]) is int and obj["schema"]==1,"Expected rules schema 1")
    require(type(obj["record_labels"]) is list and 1<=len(obj["record_labels"])<=12,"Invalid record labels")
    used=set()
    def labels(xs):
        require(type(xs) is list and 1<=len(xs)<=12,"Invalid label list")
        out=[]
        for x in xs:
            require(type(x) is str and 1<=len(x)<=80 and "\n" not in x and "\r" not in x and ":" not in norm(x) and "=" not in norm(x),"Invalid label")
            n=key(x);require(n and n not in used,"Duplicate normalized label: "+n);used.add(n);out.append(n)
        return out
    records=labels(obj["record_labels"])
    require(type(obj["fields"]) is list and 1<=len(obj["fields"])<=30,"Invalid fields")
    fields=[];ids=set()
    for f in obj["fields"]:
        require(type(f) is dict and set(f)=={"id","labels","kind"},"Invalid field")
        require(type(f["id"]) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}",f["id"]) and f["id"] not in ids,"Invalid or duplicate field id")
        require(type(f["kind"]) is str and f["kind"] in KINDS,"Unknown kind")
        ids.add(f["id"]);fields.append({"id":f["id"],"kind":f["kind"],"labels":labels(f["labels"])})
    return {"schema":1,"record_labels":records,"fields":fields}
def normalize_value(s,kind):
    """(unit, canonical); refuse ambiguous rather than guessing."""
    v=norm(s)
    require(0<len(v)<=500,"Empty or oversized value")
    if kind=="amount":
        # Explicit currency; never infer from a glyph or exchange rates.
        m=re.fullmatch(r"([A-Za-z]{3})\s+([+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,6})?)",v)
        if not m:
            n=re.fullmatch(r"([+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]{1,6})?)\s+([A-Za-z]{3})",v)
            require(n is not None,"Amount needs explicit ISO currency and unambiguous decimal")
            currency,number=n.group(2).upper(),n.group(1)
        else: currency,number=m.group(1).upper(),m.group(2)
        require(currency in CURRENCIES,"Unsupported or ambiguous currency")
        require(len(number.replace(",",""))<=30,"Amount too large")
        n=decimal.Decimal(number.replace(",",""))
        # No binary float or rounding.
        amount=format(n,"f")
        if "." in amount:amount=amount.rstrip("0").rstrip(".")
        if n==0:amount="0"
        return currency,amount
    if kind=="date":
        m=re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})",v) or re.fullmatch(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日",v)
        require(m is not None,"Use YYYY-MM-DD or YYYY年M月D日")
        return "date",datetime.date(*map(int,m.groups())).isoformat()
    if kind in {"identifier","version"}:
        require(all(c.isalnum() or c in "-_./+" for c in v) and len(v)<=120,"Invalid identifier/version")
        return kind,v
    return "text"," ".join(v.split())
def record_id(v):
    v=norm(v);require(0<len(v)<=100 and all(c.isalnum() or c in "-_./" for c in v),"Invalid explicit record ID");return v
def extract_claims(text,rules,meta):
    # The original line and original anchor line are retained, not the normalized string.
    lookup={lab:f for f in rules["fields"] for lab in f["labels"]}
    anchors=set(rules["record_labels"]);rec=None;anchor=None;claims=[];notes=[]
    for line_no,raw in enumerate(text.splitlines(),1):
        # Only literal line-level labels. PDF reading order may differ from visual order.
        m=re.match(r"^\s*([^:=：\n]{1,100})\s*[:=：]\s*(.*?)\s*$",raw)
        if not m:continue
        label,val=key(m.group(1)),m.group(2)
        if label in anchors:
            try:rec=record_id(val);anchor={"line":line_no,"excerpt":raw}
            except ValueError as e:
                rec=None;anchor=None;notes.append({**meta,"line":line_no,"excerpt":raw[:1000],"excerpt_truncated":len(raw)>1000,"reason":str(e)})
            continue
        f=lookup.get(label)
        if not f:continue
        if rec is None:
            notes.append({**meta,"line":line_no,"excerpt":raw[:1000],"excerpt_truncated":len(raw)>1000,"reason":"Field without a valid earlier record anchor on this page"});continue
        try:unit,value=normalize_value(val,f["kind"])
        except (ValueError,decimal.InvalidOperation) as e:
            notes.append({**meta,"line":line_no,"excerpt":raw[:1000],"excerpt_truncated":len(raw)>1000,"record":rec,"field":f["id"],"reason":str(e)});continue
        claims.append({**meta,"line":line_no,"excerpt":raw,"anchor":anchor.copy(),"record":rec,"field":f["id"],"kind":f["kind"],"unit":unit,"value":value,"raw_value":val})
    return claims,notes
def _findings(claims):
    """Cross-document differential claims; identity is explicit record+field, not semantic proof."""
    groups=defaultdict(list)
    for c in claims:groups[(c["record"],c["field"])].append(c)
    out=[]
    for (rec,field),rows in sorted(groups.items()):
        units=defaultdict(list)
        for c in rows:units[c["unit"]].append(c)
        # One group per record+field+unit, with every source line for traceability.
        for unit,items in sorted(units.items()):
            vals=defaultdict(set)
            for c in items:vals[c["value"]].add(c["file_sha256"])
            if len(vals)<2:continue
            distinct=set().union(*vals.values())
            kind="cross_document_difference" if len(distinct)>=2 else "within_document_difference"
            out.append({"kind":kind,"record":rec,"field":field,"unit":unit,"values":sorted(vals),"documents":len(distinct),"evidence":items})
        if len(units)>1:
            out.append({"kind":"incomparable_units","record":rec,"field":field,"unit":None,"values":sorted(units),"documents":len({c["file_sha256"] for c in rows}),"evidence":rows})
    return out
def findings(claims):
    # OCR must never convert uncertain recognition into a text-layer finding.
    certain=_findings([c for c in claims if c.get("method","text")=="text"])
    for f in _findings(claims):
        if any(c.get("method")=="ocr" for c in f["evidence"]):
            f["original_kind"]=f["kind"]
            f["kind"]="ocr_incomparable_units" if f["kind"]=="incomparable_units" else "ocr_review_difference"
            certain.append(f)
    return certain
def extract_ocr_claims(text,rules,meta,ocr):
    # Import late to keep pure core normalization independently usable.
    from ocr_support import details_for
    claims,notes=extract_claims(text,rules,{**meta,"method":"ocr"})
    accepted=[]
    for c in claims:
        field=details_for(ocr,c["line"]);anchor=details_for(ocr,c["anchor"]["line"])
        c["ocr"]=field;c["anchor"]["ocr"]=anchor
        if min(field["confidence"],anchor["confidence"])<ocr["confidence_min"]:
            notes.append({**c,"reason":"OCR confidence below configured threshold on field or record anchor"})
        else:accepted.append(c)
    for n in notes:
        if "ocr" not in n:n["ocr"]=details_for(ocr,n["line"])
    return accepted,notes
def search_lines(text,terms):
    # Unicode normalized AND query, on the SAME extracted line, preserving original evidence.
    terms=[folded(t) for t in terms]
    for n,line in enumerate(text.splitlines(),1):
        candidate=folded(line)
        if all(t in candidate for t in terms):yield n,line
