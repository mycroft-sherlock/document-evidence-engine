# 文档证据引擎 · Document Evidence Engine v0.4.0

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) [![Preview release](https://img.shields.io/badge/release-v0.4.0-blue.svg)](https://github.com/mycroft-sherlock/document-evidence-engine/releases/tag/v0.4.0)

**Try in 3 minutes / 三分钟先看真实报告：** 245 synthetic PDFs; trace explicit field differences to source page, text line and record ID. 245 份合成 PDF，逐条追溯字段差异来源。

[快速上手 · Quickstart](QUICKSTART.md) · [Download preview · 下载预览版](https://github.com/mycroft-sherlock/document-evidence-engine/releases/tag/v0.4.0) · [Tester feedback · 试用反馈](https://github.com/mycroft-sherlock/document-evidence-engine/discussions/1)

[![Watch the bilingual demonstration / 观看真实报告演示](document-evidence-engine-demo-cover.png)](https://github.com/mycroft-sherlock/document-evidence-engine/raw/refs/heads/main/document-evidence-engine-demo.mp4)

[Watch or download the demo video / 观看或下载短片（无声双语字幕）](https://github.com/mycroft-sherlock/document-evidence-engine/raw/refs/heads/main/document-evidence-engine-demo.mp4)

MIT applies to original project software and documentation as described in [third-party notices](THIRD-PARTY.md). The accepted historical release tag and ZIP remain unchanged. / 原创部分按 MIT 授权，第三方内容遵循原许可；历史标签及已验收 ZIP 不变。


**不是聊天机器人，也不是简单 PDF 阅读器。** 把数百份 PDF 的可提取文本建立本地 SQLite 索引；用明确的记录编号和字段规则，识别跨文档的金额、日期、版本、编号差异。每条发现都有相对文件路径、PDF 物理页、提取文本行、记录锚点与 SHA256。没有依据就标为待核查，而不是猜测。

**v0.4 新增：** 离线证据复核台账，支持筛选、批量填写人工结论、理由和审阅者，导出并验证决定。证据指纹变化自动标记旧记录过期，必须重新审阅；未再检出的历史记录保持可查但不能重新写判断。

**v0.3 保留：** 增量审核按实际文件 SHA256 复用完全读取的文字层页面，新增、变动、未再检出与持续差异都有前后证据，历史目录只读保留。重新核对当前来源，避免把文件移除误当成问题解决。

**v0.2 保留：** 可选本地 OCR，识别没有文字层的扫描页；把识别结果与可提取文字层分开判定。低置信度字段或记录锚点不会加入候选差异；高置信度也只算需要人工复核的 OCR 线索。证据保留原扫描页渲染与红色字段、绿色编号定位。

![实测报告](report-preview.png)

[复核台账](review-status-preview.png) · [证据过期示例](review-stale-preview.png) · [增量变化报告](history-preview.png) · [前后数值证据](history-value-evidence.png) · [差异证据](conflict-preview.png) · [全文检索](search-preview.png) · [中文扫描件原页定位](ocr-location-preview.png)

## 立即试用

需要 Python 3.10+（实测 Python 3.12）；安装依赖后完全在本机运行，不调用 AI API 或云端服务。

```sh
python -m pip install -r requirements-dev.txt
python demo.py demo-evidence
```

打开 `demo-evidence/audit/report.html` 和 `demo-evidence/search/search.html`。演示生成 **245 份真实合成 PDF**、482 个可索引页、961 条字段主张，并用独立断言核对 15 处跨文档差异、1 处单文档内部差异和 1 个不同币种分组。可直接解压随包的 `sample-evidence.zip` 查看合成文档及已生成证据，无须安装 Python。

## 对自己的文件使用

正式使用只需 `python -m pip install -r requirements.txt`。将可信本地 PDF 放入一个目录，复制 `sample-rules.json`，按文档实际使用的记录编号和字段标签配置规则。

```sh
python engine.py audit --input ./documents --rules sample-rules.json --out ./audit-001
python engine.py search --index ./audit-001/evidence.sqlite --term "总金额" --term "USD" --limit 100 --out ./search-001
python engine.py verify --index ./audit-001/evidence.sqlite --input ./documents
```

- **审阅**：HTML 提供差异分组、原文证据、文件索引覆盖及待核查事项；JSON 供进一步处理。
- **搜索**：Unicode 规范化后的同一抽取文本行 AND 匹配，显示原文、物理页、行号及匹配总数。
- **复核**：重新读取原文件字节、重提取索引页并核对已存证据原文与锚点；源文件变化、缺失、新增或证据文本不匹配都会提示。不是数字签名或防篡改存证。
- 原 PDF 不会被修改或上传。输出目录必须不存在，防止覆盖历史报告。

## 人工复核台账（v0.4）

生成独立复核工作台，打开其中的 `review.html`，按记录编号/来源/状态筛选、展开原文、填写人工结论与理由。可批量选择可见分组；隐藏已选项会阻止批量填入，避免误操作。草稿仅在当前页面；填写审阅者后点击“导出决定 JSON”。

```sh
python engine.py review --audit ./audit-001 --out ./review-001
# 先在 review.html 导出 review-decisions.json，然后导入：
python engine.py review --audit ./audit-001 --prior-ledger ./review-001/ledger.json --decisions ./review-decisions.json --out ./review-002
# 下一轮审核沿用已保存台账，自动重新检查证据：
python engine.py review --audit ./audit-002 --prior-ledger ./review-002/ledger.json --out ./review-003
```

只有决策批的审计索引/报告 SHA、当前台账 SHA 与每项证据指纹完全匹配才接受；整个批次先验证再写入新目录，不覆盖旧台账。人工结论会因文件字节、来源位置、字段值或 OCR 证据改变而过期。若已审阅分组本轮未再检出，仅展示历史记录，不能写当前判断。此前未审阅的未检出分组仍可从 changes.html 查看。

四类人工记录：确有字面差异、有意版本变化、识别/提取错误、待进一步核查。它们只是**人填写的结论**，不是系统确认或法律鉴定；没有电子签章、用户认证或并发合并。OCR 图像请从原 audit 报告查看。台账可能包含私人备注和来源信息，勿公开上传。

实测可解压 sample-evidence.zip，打开 review-demo/updated-final/review.html；或运行 `python review_demo.py new-review-demo`。样本人工决定均为合成演示，不代表真实文件被审阅。

## 连续审核：增量更新与变化追踪

第一次正常 audit；下一轮在同一份规则文件（字节 SHA256 相同）下使用：

```sh
python engine.py update --input ./documents --rules sample-rules.json --previous ./audit-001 --out ./audit-002
```

新目录包含本轮 report.html、report.json、evidence.sqlite，另有 changes.html / changes.json。每次都重新读取并 SHA256 所有当前 PDF；只复用同版本提取器、完全可读、字节相同且缓存页文本哈希一致的纯文字层文件。复制/移动同字节文件可以复用但来源路径重新建立。OCR、部分读取、损坏文件重新尝试；旧版索引缺少提取器元数据时第一轮完整读取。旧目录不会被覆盖。

报告区分：新检出、规范值集合变化、证据来源变化、未再检出、仍存在。未再检出不意味着问题已解决：可能是文件移除、读取失败或字段变化。报告还列出文件新增/删除/字节改变及相同内容的路径提示（不证明重命名），保留旧、新索引散列。使用 `verify` 重新核对源字节和提取结果。规则或 OCR 工具版本变更需要重新完整审核，不混用基线。OCR 重新识别可能随模型变化产生差异，仍只作为待人工审阅的候选。

用包内合成材料直接运行 `python -m pip install -r requirements-dev.txt` 后 `python update_demo.py new-history-demo`；或解压 sample-evidence.zip，打开 history-demo/updated/changes.html。实测 245 PDF 复用 473 页、与完整审核结果一致。

## 扫描 PDF（可选 OCR）
先在本机安装 Poppler（含 `pdftoppm`）和 Tesseract，并确认两条命令在 PATH 上。语言模型需自行安装：用 `tesseract --list-langs` 查看，英文需要 eng；中英混合需要 eng 和 chi_sim。工具不会自动下载或调用在线 OCR。

```sh
python engine.py audit --input ./documents --rules sample-rules.json --out ./audit-ocr-001 --ocr --ocr-langs eng+chi_sim --ocr-confidence 85 --ocr-max-pages 30
```

仅对没有可抽取文字/文字提取失败的页面尝试 OCR；不会对含部分文字层的图文混合页自动补全。每页最长边 2200px、每套件 1–100 次 OCR 尝试（默认30），解析失败、预算耗尽和缺失语言不隐藏。扫描图像保存在本地报告目录，OCR 搜索只复制匹配页图像到搜索报告。若使用 OCR 复核，必须保持原扫描图像与相同可复现的 Tesseract/语言模型/渲染环境。

实测可运行：`python ocr_demo.py new-ocr-demo`（英文）；中文另需已安装 chi_sim 和支持中文的本地字体，用 `--langs eng+chi_sim --cn-font PATH`。示例报告无需安装 OCR 引擎即可直接打开和核对：解压 sample-evidence.zip，打开 ocr-demo/audit/report.html。

## 规则例子

```json
{
  "schema": 1,
  "record_labels": ["Record ID", "单据编号"],
  "fields": [
    {"id":"total","labels":["Total","总金额"],"kind":"amount"},
    {"id":"due_date","labels":["Due date","截止日期"],"kind":"date"}
  ]
}
```

只对明确编号下同一页的字段值进行比对，不跨页自行推断身份。金额必须有明确币种，精确十进制；不同币种不做换算。日期须使用不歧义格式。详情见 MANUAL.md。

## 诚实的边界

“跨文档差异”表示不同内容文件声称的字面字段值不同，**不证明谁正确、哪个版本有效或确有事实矛盾**。重复字节文件不会被当作不同证据，但不同哈希也不证明两份文档来自独立来源。PDF 抽取顺序可能不同于视觉排版；请核对原始物理页。

支持 PDF 文字层与可选图像页 OCR；不具备复杂表格语义、混合页文字补全、DOCX、自动自然语言事实识别。OCR 置信度不是识别正确概率，候选差异必须目视原页。无文字页、错误文件和超限均在报告中显式标记；未发现差异不等于没有冲突。请使用可信本地文件：此工具不是用于任意恶意 PDF 的安全沙箱。索引和报告含明文文件路径、文档提取文本、OCR 转录与完整渲染扫描页，不应未经审阅分享或上传。未验证 Windows/macOS 安装。
