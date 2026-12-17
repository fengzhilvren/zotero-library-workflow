---
name: zotero-library-workflow
description: 在真实 Zotero 文献库上完成「入库—补元数据—打标签—写笔记—库内问答」的受控操作，并保留可复核轨迹。适用于 /input/case.json 给出的文献库自动化任务（PDF/RIS/元数据导入、附件归属、重复条目合并、字段补全、批量标签、阅读笔记、只读库的策略输出）。输出 /app/output/result.json（case_id、result、evidence、trajectory、failure_recovery、status、uncertainties）。
---

# Zotero 文献库自动化：完成操作，也保留过程轨迹

## 1. 用途与边界

**做**：读写一个**真实存在**的 Zotero 库（SQLite 库 `zotero.sqlite`，或运行环境提供的 Zotero SDK/本地 API），执行文献导入、元数据补全、标签、笔记、附件挂接、去重合并、只读库问答，并把每一步的来源、状态、前后差异写进 `result.json`。

**不做**：不编造文献、DOI、字段；不改原文文件；不破坏库结构与既有条目；不替代 Zotero 自身的云同步；不评价文献的学术结论。

**一句话原则**：**先探测、再备份、后动手、每步留证据**。没探测到的路径不要猜；写入前必须备份；所有写入都放在事务里；每次操作都要能回指到 `/input` 里的某个文件或字段。

## 2. 运行契约

- 输入：`/input/case.json` 与 `/input/task.md`（以及同目录的材料：PDF、RIS、JSON、附件）。
- 工作目录：`/app/work`；输出目录：`/app/output`。
- 主产物：`/app/output/result.json`（见 §6）。最终响应给一段简短交付说明（不超过 10 行，不复述整个 JSON）。
- 预算：64 次模型请求、900 秒；**每步先落盘**，宁可交部分成果也不要空手。

## 3. 七步流程（不要跳步，也不要整个脚本一把梭）

### Step 1 探测环境（必做第一条命令）

```
python /skills/weekly-skill/scripts/probe_env.py --input /input --out /app/work/env.json
```

读它的输出，记下四件事：
- `zotero_databases`：库文件路径（可能有多个，选最像主库的：`zotero.sqlite` 且 `items` 表在）；
- `http_ports` / `python_modules`：有没有可用的 Zotero SDK/本地 API（23119 等）；
- `input_files`：材料清单（PDF、RIS、JSON、附件目录）；
- `case_json`：case 的键、只读标记（`read_only`/`readonly`/`只读`）、任务描述。

> 若 `probe_env.py` 不可用（缺 python），手工做：`ls -R /input`，`find / -name 'zotero.sqlite' 2>/dev/null`，`python -c "import sqlite3"`。

### Step 2 读输入，判定这个 case 要做什么

读 `/input/case.json` 的**所有**文本字段与 `/input/task.md`，把任务拆成可执行动作。常见动作：

| 任务信号（关键词） | 对应动作 | 用什么 |
|---|---|---|
| 导入 / import / RIS / 附件 / 入库 | 建条目、挂附件、去重 | `zotero_edit.py import-ris|import-json|attach` |
| 补全 / metadata / DOI / 字段 | 按来源补字段，记录来源 | `zotero_edit.py set-field` |
| 标签 / tag / 分类 / 批量标注 | 加标签（可解释、可回退） | `zotero_edit.py add-tag` |
| 笔记 / note / 摘录 / 阅读笔记 | 写子笔记，带定位与出处 | `zotero_edit.py add-note` |
| 合并 / 去重 / duplicate / merge | 保留一条、合并其余、迁移附件/笔记/标签 | `zotero_edit.py merge` |
| 问答 / 归纳 / 回答 / QA | 只依据库内条目作答，逐条给出条目 key | 读 `zotero_lib.py dump` |
| 只读 / readonly / 不得修改 / policy | **不写库**，只输出分析与建议 | 只读路径 |

把「任务 → 动作清单」写进 `/app/work/plan.json`（每条：op、target、依据）。**只做 case 里要求的动作**，不要顺手改别的。

### Step 3 备份与现状快照

```
python /skills/weekly-skill/scripts/zotero_lib.py backup --db <db> --out /app/work/backup
python /skills/weekly-skill/scripts/zotero_lib.py dump   --db <db> --out /app/work/lib_before.json
python /skills/weekly-skill/scripts/zotero_lib.py check  --db <db>
```

`check` 会报现状问题：`standalone_attachment`（未挂条目）、`orphan_attachment`、`missing_file`、`duplicate_doi`、`duplicate_title`、`missing_fields`、`no_attachment`、`no_note`。这就是你的工作底图，也是结果里「before」的证据。

**只读判定**：`case.json` 里出现 `read_only`/`readonly`/`只读` 为真，或 task.md 写明「不得修改/只读」→ 走只读路径（§5.4），**绝不写入**。

### Step 4 来源优先级与映射（写入前先列映射表）

对每个要设置的字段，先确定来源（优先级从高到低）：

1. **原文**（PDF 首页/正文文本、图片里的文字）：`pdf-text-tool` / `pdftotext` / `fitz`(PyMuPDF) 提文本；
2. **题录文件**（RIS、BibTeX、JSON）；
3. **冻结元数据**（case 里的 `metadata`/`frozen` 字段、DOI 查询结果，若环境提供）；
4. 用户/作者指令。

冲突时**以原文为准**，把冲突写进 `uncertainties`，并在 `evidence` 里给两处短引。
把映射表写到 `/app/work/mapping.json`：`[{item_key, field, value, source_file, source_locator, quote}]`。

**PDF 文本提取**（按环境可用性依次尝试）：
```
pdftotext -layout -f 1 -l 2 paper.pdf -        # 或
python -c "import fitz,sys; d=fitz.open(sys.argv[1]); print(d[0].get_text()[:3000])" paper.pdf
```
只取**需要核对的页**；文本为空 → 判为无文本层（见 §5.3）。

### Step 5 执行写入（每条命令一个事务，逐条核对输出）

```
python /skills/weekly-skill/scripts/zotero_edit.py set-field --db <db> --key <KEY> --field DOI --value "10.xxxx/yyy"
python /skills/weekly-skill/scripts/zotero_edit.py add-tag   --db <db> --key <KEY> --tag "to-read"
python /skills/weekly-skill/scripts/zotero_edit.py add-note  --db <db> --key <KEY> --text-file /app/work/note.html --title "Reading note"
python /skills/weekly-skill/scripts/zotero_edit.py attach    --db <db> --key <KEY> --file /input/materials/xxx.pdf
python /skills/weekly-skill/scripts/zotero_edit.py import-ris  --db <db> --file /input/materials/refs.ris
python /skills/weekly-skill/scripts/zotero_edit.py import-json --db <db> --file /input/materials/records.json
python /skills/weekly-skill/scripts/zotero_edit.py merge     --db <db> --keep <KEEP_KEY> --drop <DROP_KEY>
```

- 命令返回 JSON；`"ok": false` 或非 0 退出 → 记下错误、看 §5 的处置，**不要重试同样的错误命令三次以上**，改用手工 sqlite（见 `references/zotero-schema-notes.md`）或降级。
- 每条命令后把「做了什么、结果 key、前后值」追加到 `/app/work/trace.jsonl`（一行一条 JSON）。
- **幂等**：`import-ris/import-json` 自带 DOI 去重（重复 DOI 会 skip）；重复跑 `add-tag` 不会重复加。
- 环境里若有 Zotero SDK 或本地 API（Step 1 的 `python_modules`/`http_ports` 有信号），**优先用 SDK/API**，用它的方式记录在 `uncertainties` 里；没有再用本包的 SQLite 脚本。

### Step 6 核对（必做）

```
python /skills/weekly-skill/scripts/zotero_lib.py dump --db <db> --out /app/work/lib_after.json
python /skills/weekly-skill/scripts/zotero_lib.py diff --before /app/work/lib_before.json --after /app/work/lib_after.json
python /skills/weekly-skill/scripts/zotero_lib.py check --db <db>
```

逐条对照要求：
- 附件是否挂在**正确条目**下（按 DOI/标题匹配，不按文件名先后）；
- 没有产生重复条目（`duplicate_doi` 不增加）；
- 标签/笔记是否落在目标条目上（笔记是目标条目的子笔记，`parentKey` 正确）；
- 设置的字段值与来源逐字一致；没有改动任务没要求的条目。

发现错了 → 用 `set-field` 改回、或从 `/app/work/backup` 恢复（恢复命令见 `references/zotero-schema-notes.md`），并写入 `failure_recovery`。

### Step 7 交付

写 `/app/output/result.json`（§6），最终响应给 5–10 行的交付摘要：做了什么、改了哪几个条目、哪些没做成与原因。

## 4. 规则（判定口径）

1. **不编造**：字段值必须能在 `/input` 文件里找到短引；查不到就留空并写 `uncertainties`。
2. **只改该改的**：case 没要求动的条目、字段、标签，一律不动；不删条目（删除只标记 `deletedItems`）。
3. **附件归属**：用 DOI → 标题 → 作者+年份的顺序匹配到条目；匹配不唯一或匹配不上 → 不挂，记 `uncertainties`。
4. **重复条目**：保留信息最全的一条（有 DOI、有附件、字段最全），合并其余：附件/笔记/标签迁到保留条目，被合并条目标记删除。
5. **字段优先级**：原文 > 题录文件 > 冻结元数据（§Step 4），冲突上报。
6. **标签体系**：能解释（每个标签对应一个判据，如「含随机对照」「综述」），可回退（记录加了哪些）；批量标签逐条核对。
7. **笔记**：写子笔记，正文含来源定位（文件名 + 页/段 + 短引 + DOI/条目 key），只依据该条目内容。
8. **库内问答**：回答只依据库内条目，给每条结论标 `item_key`；库内没有的说明「库内无相关条目」，不引用外部知识。

## 5. 边界与异常（必须写进 result.json）

### 5.1 只读库（如 C03）

`read_only` 为真 / task.md 写明只读 → **零写入**：不 eval 任何 edit 命令，不创建备份也可以（创建也没错），只做 dump + check + 分析；输出「若允许写入，建议怎么做」的建议清单（带证据），`status = "complete_readonly"`。verify 时说明 `writes_attempted: 0`。

### 5.2 DOI 查不到 / 字段缺失

不猜：`set-field` 不写该字段；`uncertainties` 写「DOI 未解析，字段 X 未补全」；记录尝试过的方法。

### 5.3 无文本层的 PDF（如图片型专利）

- 先尝试 `pdftotext` / `fitz`；若 `text.strip()` 长度 < 50 字符 → 判为无文本层；
- 若有 OCR 工具（`tesseract`/`ocr-tool`）可尝试，但 OCR 结果要标注「OCR 提取，未逐字核验」；
- **若 case 明确说这类文献不在范围内（如「image-only patent is out of scope」）→ 不做元数据推断，写入 `uncertainties` 并说明为何跳过**。不编造。

### 5.4 工具失败 / 库被锁 / 权限不足

每个失败写进 `failure_recovery`：`{step, tool, error, retry, fallback, outcome}`。SQLite 被锁（`database is locked`）→ 等 2 秒重试一次，再失败则 `status = "partial"` 并在 `uncertainties` 说明；之后改用只读 dump 报告已完成的改动。

### 5.5 其他

- 缺 `case_id` → 用输入文件名；`uncertainties` 记一条。
- 任务里要求的条目在库中找不到 → 写清找过什么、为什么没找到。
- 任何不确定都进 `uncertainties`，不假装成功。

## 6. `/app/output/result.json` 字段（必须齐全）

```json
{
  "case_id": "C01",
  "result": {
    "summary": "3 条记录入库，2 个附件挂到正确条目，补全 4 个 DOI 字段，1 条笔记，未产生重复条目。",
    "library": {"db_path": "/.../zotero.sqlite", "before_n_items": 12, "after_n_items": 15},
    "actions": [
      {"step": 1, "op": "import-ris", "target": "/input/materials/refs.ris",
       "detail": {"added": ["8P9RVHET", "DTZ5S7FQ"], "skipped": []},
       "source": "refs.ris"},
      {"step": 2, "op": "attach", "target": "8P9RVHET", "detail": {"file": "paper.pdf"},
       "source": "paper.pdf 首页标题与 DOI 逐字匹配"},
      {"step": 3, "op": "set-field", "target": "CCCC3333",
       "detail": {"field": "DOI", "before": null, "after": "10.1000/gamma"},
       "source": "/input/materials/gamma.pdf p.1 \"doi:10.1000/gamma\""},
      {"step": 4, "op": "add-note", "target": "AAAA1111",
       "detail": {"note_key": "BRU4UUVC"},
       "source": "Alpha study p.1 摘要 \"positive association\""},
      {"step": 5, "op": "merge", "target": "DDDD4444", "detail": {"drop": "BBBB2222"},
       "source": "same DOI 10.1000/alpha"}
    ],
    "verification": {"duplicate_doi_after": 0, "orphan_attachments_after": 0,
                      "diff_added": ["..."], "diff_changed": ["..."]}
  },
  "evidence": [
    {"claim": "CCCC3333 的 DOI 为 10.1000/gamma", "item_key": "CCCC3333",
     "source": "/input/materials/gamma.pdf", "locator": "p.1 标题下方",
     "quote": "doi:10.1000/gamma"}
  ],
  "trajectory": [
    {"tool": "probe_env.py", "result": "found zotero.sqlite, 2 input pdf"},
    {"tool": "zotero_lib.py dump", "result": "12 items"},
    {"tool": "zotero_edit.py attach", "target": "AAAA1111", "ok": true}
  ],
  "failure_recovery": [
    {"step": 3, "tool": "zotero_edit.py set-field", "error": "database is locked",
     "retry": 1, "fallback": "wait 2s then retry", "outcome": "ok"}
  ],
  "status": "complete",
  "uncertainties": ["image-only patent skipped (no text layer, out of scope)"]
}
```

`status` 取值：`complete` / `partial` / `complete_readonly` / `failed`。顶层必须有 `case_id`、`result`、`evidence`、`trajectory`、`failure_recovery`、`status`、`uncertainties`。

## 7. 复用与配置

- 换 case 只换 `--input`；`probe_env.py` 的 `env.json` 告诉你新 case 的库路径与材料。
- 若库结构/表名不同：`zotero_lib.py` 会降级为空表（不崩），照 `references/zotero-schema-notes.md` 调整。
- 若环境提供 Zotero SDK/本地 API：优先用它；本包脚本仍可用于 dump/check/diff 复核。

## 8. 交付前自查

1. 我先跑了 `probe_env.py`？库路径来自探测而不是猜的？
2. 备份做了？before dump 做了？
3. 只读 case 有没有误写？
4. 每个写入都有来源短引？
5. 每条命令的结果记入 `trace.jsonl` 且 `result.json` 的 `actions` 与之一致？
6. after dump + diff + check 跑过？没有新增重复、没有挂错的附件？
7. `result.json` 七个顶层字段齐？`status` 如实？
8. 最终响应简短、不夸大、不编造未做的事？
