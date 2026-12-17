# SUBMISSION

## 好任务

**任务类型**：Zotero 文献库一侧的受控自动化——把「PDF/题录入库 → 附件归属 → 元数据补全 → 标签 → 笔记 → 库内问答」这条链在真实 Zotero 库上跑通，并留下能复核的轨迹。

**适用对象与场景**：科研人员或科研团队的本地 Zotero 库（`zotero.sqlite`）里，附件没挂到正确条目、字段只补了一半、重复条目成片、标签打错、笔记与正文对不上——这些问题会让后续的元数据、标签、笔记和库内问答全部错位。本 Skill 让 Agent 在给定 `case.json`（任务说明 + 材料）后，探测库、做备份、按来源优先级补字段、按 DOI/标题匹配挂附件、按规则加标签写笔记、必要时合并重复，并交付可回查的结果与失败说明。

**典型输入**：`/input/case.json`（任务描述、只读标记、材料清单）+ `/input/task.md` + 同目录 PDF、RIS、JSON、附件。

**期望产出**：`/app/output/result.json`（`case_id`、`result`（summary / library before-after / actions / verification）、`evidence`（字段来源短引）、`trajectory`、`failure_recovery`、`status`、`uncertainties`）；最终响应给 5–10 行摘要。

**明确不处理**：文献结论的学术正确性；替代 Zotero 自身同步；编造缺失字段；改动任务没要求的条目；对图片型/无文本层的专利文献硬推元数据；在只读库上写入。

**为什么值得做**：这条链上的错都是"静默错位"——附件挂错条目、标签落到邻近条目、批量中断留下重复——事后只留一张成功截图，谁也说不清。把「探测 → 备份 → 映射 → 事务写入 → 前后 diff 核对 → 失败可解释」固化成可复用的 Skill，能让每一步都回到原始材料与库状态，是进入真实科研流程的前提。

## 好作品

**入口 `SKILL.md`**：七步流程（探测环境 → 读输入定动作 → 备份+dump+check → 来源优先级与映射 → 事务写入 → dump/diff/check 核对 → 交付），外加四条边界（只读库零写入、无文本层/图片型专利不编造、DOI 查不到留空、工具失败写 `failure_recovery`）与 `result.json` 七字段契约。

**脚本（仅标准库，无第三方依赖）**：

| 脚本 | 作用 |
|---|---|
| `scripts/probe_env.py` | 探测环境：`/input` 文件清单、`case.json` 键与标量、候选 `zotero.sqlite` 及表、SDK / 本地 API 端口（23119 等）、可用的 PDF/OCR/浏览器工具与 Python 模块；写 `env.json` |
| `scripts/zotero_lib.py` | 只读：`find`、`dump`（条目/字段/作者/标签/笔记/附件/集合，带 deleted 标记）、`check`（孤立附件、孤儿子笔记、缺失文件、重复 DOI、重复标题、缺失字段）、`diff`（前后快照差异）、`backup`（主库 + -wal/-shm/-journal） |
| `scripts/zotero_edit.py` | 写入（每个命令一个事务，失败回滚）：`new-item`、`import-ris`、`import-json`（DOI 幂等去重）、`set-field`、`add-tag`、`add-note`（子笔记）、`attach`（linkMode 2）、`merge`（迁移附件/笔记/标签并软删） |

**参考与示例**：`references/zotero-schema-notes.md`（真实 Zotero 表结构、库结构不同时的兜底、恢复命令、手工 SQL）、`references/source-priority-and-evidence.md`（字段来源优先级、冲突、无文本层/只读/锁库处置、库内问答口径）、`references/library-checks.md`（`check` 每类问题的含义与处置）、`examples/example-1.md`（合成库的完整运行记录）。

**判定规则**：来源优先级 原文 > 题录文件 > 冻结元数据 > 作者说明；冲突以原文为准并上报；附件按 DOI→标题→作者+年份 匹配，不按文件名；重复条目保留最全一条、其余合并软删；只写任务要求的内容；只读库零写入并输出建议。

**调用与复用**：换 case 只换 `--input`；`python /skills/weekly-skill/scripts/probe_env.py --input /input --out /app/work/env.json` 起步；库结构不同时 `dump` 会给出空表而不是崩溃，照 `references/zotero-schema-notes.md` 调整；环境提供 SDK/API 时优先用 SDK，本包脚本仍用于 dump/check/diff 复核。

## 好效果

**实际做过的验证**（本机合成库，非官方隐藏案例）：

| 验证 | 做法 | 结果 |
|---|---|---|
| 建库 | 用真实 Zotero 表结构（items/itemData/fields/itemDataValues/creators/itemCreators/creatorTypes/tags/itemTags/itemNotes/itemAttachments/collections/deletedItems/libraries）建一个含 4 条目 + 2 附件 + 1 笔记 + 1 重复 DOI 的库 | `dump` 7 items，counts journalArticle 4 / attachment 2 / note 1 |
| 读与诊断 | `zotero_lib.py check` | `standalone_attachment 1, standalone_note 1, missing_file 2, duplicate_doi 1, missing_fields 1` |
| 写入链路 | 依次 `import-ris`、`import-json`、`set-field`、`add-tag`、`add-note`、`attach`、`merge` | 新增 5 条目/附件/笔记；重复 DOI 被 `import-json` skip；标签 2 个、子笔记 parentKey 正确、附件 parent 正确；合并后 drop 条目进 `deletedItems` |
| 前后核对 | `dump after` + `diff` | `added` 5 个 key、`changed` 2 条（tags、DOI）、`removed` 0（软删） |
| 探测 | `probe_env.py --input <dir>` | 找到 `zotero.sqlite`（16 张表）、输入文件清单、case 键与标量（`read_only: false`）、python 模块可用性；耗时约 12 秒 |
| 失败处理 | 第一次 `import-ris` 因 SQL 列名歧义失败 | 输出 `{"ok": false, "error": "ambiguous column name: itemID"}` 且**事务回滚、库未变**；修查询后重跑通过 |

**已知限制与失败情形**（如实列出）：

- 直接写 Zotero SQLite 依赖真实表结构；若评测库是 Zotero 8/10 的新 schema 或 mock SDK 结构，`zotero_edit.py` 可能报缺表/缺列 → 此时转只读报告，或按 `probe_env.py` 列出的实际表手工 SQL（见 `references/zotero-schema-notes.md`）。
- `attach` 默认 linkMode 2（链接文件，不复制）；若评测要求「导入副本」（linkMode 0 + `storage:<file>`），需按参考文档手工补 `storage/<key>/` 目录。
- `probe_env.py` 的目录扫描限深度 5，库在更深处时需用 `zotero_lib.py find --roots <dir>`。
- PDF 文本提取依赖环境里的 `pdftotext` 或 `fitz`；两者都没有时只能用 `probe_env.py` 报告的 `pdf-text-tool` 资源名去试，仍失败则记 `uncertainties`。
- 未在官方三个固定案例上运行过（看不到固定案例输入），以上仅为本机合成库验证。
