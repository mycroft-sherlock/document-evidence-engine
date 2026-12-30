# 文档证据引擎：让每个跨文档发现有原文依据 / Document Evidence Engine

当你要核查上百份采购单、合同附件、项目交付记录、不同版本的 PDF，真正费时间的不只是阅读，而是找到同一个编号在不同文件中对应的金额、日期或版本，然后追溯出处。

Document Evidence Engine 在本地批量抽取 PDF 文本、按显式记录编号和字段规则核对，提供原始文件、物理页码、提取文本行、原文锚点及 SHA256。它明确区分跨文档字面差异、单文件内部差异、不同币种不可比和需要人工复核的提取问题。不会自行推理身份，更不会声称哪份文件在法律或事实意义上正确。

v0.4 增加浏览器本地人工复核台账，绑定证据指纹与审核快照，自动重排证据变化的旧结论。完整保留历史人工记录，不因来源消失而宣称已解决。

v0.3 支持跨轮增量审核：按文件哈希复用已读取的文字页、重新定位证据、对照新出现和消失的差异。245 份 PDF 实测复用 473 页，结果与完整扫描一致；新出现、值变化、证据变化和未再检出均有前后证据。

v0.2 支持可选离线 OCR，标出关键扫描区域并用最低词置信度排除不可靠字段。OCR 差异和文字层差异严格分组；中文和英文纯图片 PDF 实测试验均成功定位预设金额差异。

实际演示生成 245 份合成 PDF（中英标签混合），准确找到预设的 15 处跨文档差异，另有 1 处单文件差异和 1 个不可比币种分组。原始文件变动与已存证据文本变动也经过实际复核测试。

**Call for testers:** Document Evidence Engine is a local-first, deterministic PDF evidence index and cross-document field comparison tool. Use explicit record IDs and configurable label rules, preserve exact page/line excerpts and hashes, and verify sources again. No AI API or file uploads. Version 0.4 adds offline human review queues and decision batches bound to audit snapshots, prior ledger bytes and exact evidence fingerprints. Stale or absent evidence never silently becomes a current decision. Version 0.3 adds byte-verified text-layer cache reuse, immutable previous audit folders, and conservative finding/file lifecycle reports. A finding not seen in the new snapshot does not prove resolution. Version 0.2 adds optional local Poppler/Tesseract OCR for pages without readable text, confidence-based review, and page-image coordinate evidence. OCR candidates are never promoted to text-layer findings. It is not a semantic fact-checker, table parser, or legal audit. Test it against synthetic or trusted PDFs and tell us whether the field rules, coverage indicators and evidence help locate genuine discrepancies. Never post private source documents or unreviewed index contents.

Quick start: `python -m pip install -r requirements-dev.txt`, then `python demo.py demo-evidence`. The package includes a self-contained synthetic evidence archive for offline review.
