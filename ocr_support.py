"""Opt-in, local Poppler/Tesseract OCR. No automatic download or service call."""
from __future__ import annotations
import csv, io, math, re, shutil, struct, subprocess, tempfile
from collections import OrderedDict
from pathlib import Path
from core import sha,require,norm

SCALE=2200
MAX_PAGES=100
MAX_PNG_BYTES=22*1024*1024
def _run(args,timeout=45):
    try:
        p=subprocess.run(args,capture_output=True,timeout=timeout,check=False)
    except subprocess.TimeoutExpired as e:raise ValueError("Local OCR/render timeout") from e
    require(p.returncode==0,"Local OCR/render command failed: "+Path(args[0]).name)
    return p.stdout
def validate_options(langs,threshold,max_pages):
    require(type(langs) is str and re.fullmatch(r"[A-Za-z0-9_]{1,32}(?:\+[A-Za-z0-9_]{1,32}){0,3}",langs),"Invalid OCR language list")
    require(type(threshold) is int and 0<=threshold<=100,"OCR confidence must be 0–100")
    require(type(max_pages) is int and 1<=max_pages<=MAX_PAGES,"OCR page budget must be 1–100")
def preflight(langs,threshold,max_pages):
    validate_options(langs,threshold,max_pages)
    t=shutil.which("tesseract");p=shutil.which("pdftoppm")
    require(t and p,"OCR requires installed tesseract and pdftoppm on PATH")
    available=set(_run([t,"--list-langs"],10).decode("utf-8","replace").splitlines()[1:])
    missing=sorted(set(langs.split("+"))-available);require(not missing,"Missing local Tesseract language data: "+", ".join(missing))
    ver=_run([t,"--version"],10).decode("utf-8","replace").splitlines()[0]
    return {"languages":langs,"confidence_min":threshold,"max_pages":max_pages,"scale":SCALE,"tesseract_version":ver}
def png_size(data):
    require(data[:8]==b"\x89PNG\r\n\x1a\n" and data[12:16]==b"IHDR" and len(data)>=24,"Invalid PNG")
    w,h=struct.unpack(">II",data[16:24]);require(0<w<=SCALE+1 and 0<h<=SCALE+1,"Rendered image exceeds bounds")
    return w,h
def is_cjk(c):
    return bool(c) and ("\u3400"<=c<="\u9fff" or "\uf900"<=c<="\ufaff")
def joined(words):
    # Tesseract may emit Chinese glyphs as separate words. Join neighboring CJK
    # glyphs, but retain spaces between Latin words and between values.
    out=""
    for x in words:
        if out and not(is_cjk(out[-1]) and is_cjk(x[0])) and x not in (":","：","=","，","。") and out[-1] not in "：:=":out+=" "
        out+=x
    return out
def parse_tsv(raw,w,h):
    rows=csv.DictReader(io.StringIO(raw),delimiter="\t",quoting=csv.QUOTE_NONE)
    require(rows.fieldnames is not None and set(("level","block_num","par_num","line_num","left","top","width","height","conf","text")).issubset(rows.fieldnames),"Invalid OCR TSV header")
    groups=OrderedDict()
    for r in rows:
        if r.get("level")!="5":continue
        word=" ".join((r.get("text") or "").split())
        if not word:continue
        try:
            x,y,bw,bh=map(int,(r["left"],r["top"],r["width"],r["height"]))
            conf=float(r["conf"]);require(math.isfinite(conf) and 0<=conf<=100,"Invalid OCR confidence")
            require(0<=x<w and 0<=y<h and 0<bw<=w-x and 0<bh<=h-y,"Invalid OCR bounding box")
        except (TypeError,ValueError) as e:raise ValueError("Invalid OCR word metadata") from e
        k=(r["block_num"],r["par_num"],r["line_num"]);groups.setdefault(k,[]).append((word,x,y,bw,bh,conf))
    result=[]
    for words in groups.values():
        text=joined([x[0] for x in words]);x=min(a[1] for a in words);y=min(a[2] for a in words)
        right=max(a[1]+a[3] for a in words);bottom=max(a[2]+a[4] for a in words)
        result.append({"text":text,"confidence":round(min(a[5] for a in words),2),"bbox":[x,y,right-x,bottom-y],"words":len(words)})
    return result
def recognize(data,page,options):
    require(type(page) is int and page>=1,"Invalid physical page")
    with tempfile.TemporaryDirectory(prefix="doc-evidence-ocr-") as d:
        p=Path(d);src=p/"source.pdf";src.write_bytes(data);prefix=p/"render"
        _run(["pdftoppm","-f",str(page),"-l",str(page),"-singlefile","-scale-to",str(SCALE),"-png",str(src),str(prefix)])
        im=prefix.with_suffix(".png");require(im.is_file() and im.stat().st_size<=MAX_PNG_BYTES,"OCR image unavailable or too large")
        png=im.read_bytes();w,h=png_size(png)
        raw=_run(["tesseract",str(im),"stdout","-l",options["languages"],"--psm","6","-c","tessedit_create_tsv=1"]).decode("utf-8","replace")
        require(len(raw)<=4_000_000,"OCR output exceeds limit")
        lines=parse_tsv(raw,w,h);text="\n".join(x["text"] for x in lines)
        require(text.strip(),"No readable OCR text")
        return text,{"width":w,"height":h,"lines":lines,"image_sha256":sha(png),"languages":options["languages"],"scale":SCALE,"confidence_min":options["confidence_min"],"tesseract_version":options["tesseract_version"]},png
def details_for(meta,line):
    info=meta["lines"][line-1]
    return {"confidence":info["confidence"],"bbox":info["bbox"],"image":meta["image"],"image_sha256":meta["image_sha256"],"width":meta["width"],"height":meta["height"],"confidence_min":meta["confidence_min"]}
