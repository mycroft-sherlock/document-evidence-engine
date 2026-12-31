# Document Evidence Engine · 3-minute tour / 文档证据引擎 · 3 分钟体验

**Compare hundreds of PDFs with explicit record IDs and field rules, then see exactly where each difference comes from.** The v0.4.0 preview runs locally; it is not a semantic fact checker or a legal audit.

**用明确的单据编号和字段规则批量核查 PDF，让每处字面差异都有原文出处。** v0.4.0 预览版在本机运行，不是自动事实鉴定或法律审计工具。

## 1. Try the sample without installing Python / 无需安装 Python，先看演示

1. [Download v0.4.0 ZIP / 下载发布包](https://github.com/mycroft-sherlock/document-evidence-engine/raw/refs/tags/v0.4.0/document-evidence-engine-v0.4.0.zip).
2. Extract the ZIP. Inside, extract `sample-evidence.zip` into its own folder. / 解压发布包，再把里面的 `sample-evidence.zip` 解压到独立目录。
3. Open these HTML reports in your browser. / 用浏览器打开以下 HTML 文件（报告界面以中文为主）。

| File / 文件 | What to inspect / 看什么 |
| --- | --- |
| `audit/report.html` | 245 synthetic PDFs, 482 indexed pages, 961 field claims; 15 seeded cross-document differences. Try `PO-001`: USD 110 vs 135, with physical page and text-line evidence. / 245 份合成 PDF；检索 PO-001，查看金额 110 与 135 美元的原页、文本行证据。 |
| `ocr-demo/audit/report.html` | Expand `OCR-103` to see the highlighted scan field (red) and ID anchor (green). OCR is for review, not automatic verification. / 展开 OCR-103，查看红色字段与绿色编号锚点；OCR 差异须人工复核。 |
| `history-demo/updated/changes.html` | New, changed and not-seen differences, including 473 reused text pages in the synthetic test. / 查看新发现、证据变化、未再检出及 473 页文字层复用记录。 |
| `review-demo/updated-final/review.html` | Filter stale human review decisions; previous reasons remain visible when evidence changes. / 筛选已过期记录；证据变化时仍保留历史原因。 |

All fixtures, reviewer names and decisions are synthetic. The sample reports need no network service.
演示文件、审阅者和人工决定均为合成数据；浏览示例报告无需联网。

## 2. Generate the sample yourself / 自己生成演示

Requires Python 3.10+ (tested on Linux with Python 3.12.16). Open a terminal in the extracted **outer release ZIP** folder. Use a new output directory; the engine never overwrites an old report.

需要 Python 3.10+（已实测 Linux/Python 3.12.16）；在外层发布包解压目录打开终端。输出目录必须不存在，以免覆盖历史。

```sh
python -m pip install -r requirements-dev.txt
python demo.py demo-evidence
```

Open `demo-evidence/audit/report.html`. Verify the index against the generated originals:
打开报告，然后重新核对索引与原始合成 PDF：

```sh
python engine.py verify --index demo-evidence/audit/evidence.sqlite --input demo-evidence/corpus
```

## 3. Use your own trusted PDFs / 核查自己的可信 PDF

Installation may need internet access; the tool itself does not call AI APIs or upload files. Copy `sample-rules.json`, adapt record labels and field labels to your documents, and put trusted PDFs in `documents/`.

安装依赖可能需要联网；工具运行时不调用 AI API 或上传文件。复制 `sample-rules.json` 并按文档实际编号及字段标签修改，把可信 PDF 放进 `documents/`。

```sh
python -m pip install -r requirements.txt
python engine.py audit --input ./documents --rules sample-rules.json --out ./audit-001
python engine.py review --audit ./audit-001 --out ./review-001
```

Inspect `audit-001/report.html` and the local `review-001/review.html`. For persisted human decisions, export decision JSON in the browser, then import through the CLI into a fresh review folder; see the [manual](https://github.com/mycroft-sherlock/document-evidence-engine/blob/v0.4.0/MANUAL.md). / 查看审计报告和人工复核台，在页面导出决定 JSON 后按手册用 CLI 导入新目录，保留台账。

**Limitations / 限制：** explicit same-page record IDs and field labels only; no complex table parsing or semantic inference. Optional scan-only OCR requires separately installed Poppler and Tesseract plus language models; candidates require human inspection. Not-seen does not mean resolved. Reports/indexes may contain private plaintext or page images. Windows/macOS installation is unverified; do not treat it as a sandbox for malicious PDFs. / 仅核查显式同页编号与字段，不自动理解复杂表格或语义。可选纯扫描页 OCR 需另装 Poppler、Tesseract 和语言模型，结果须人工确认。未再检出不代表已解决。报告含原文、路径、页图，应在本地妥善保管。尚未验证 Windows/macOS 安装，不适合直接处理任意恶意 PDF。

## Feedback / 反馈

If you try the bundled sample, what was easiest or hardest to locate? Were the rule labels or page evidence clear? Please use synthetic examples, not private source files.
欢迎反馈定位证据是否清晰、规则配置是否易用。请使用合成例子，勿上传私密源文件。

[Release / 发布页](https://github.com/mycroft-sherlock/document-evidence-engine/releases/tag/v0.4.0) · [Tester discussion / 试用讨论](https://github.com/mycroft-sherlock/document-evidence-engine/discussions/1)
