# `check` 报告的每类问题怎么读、怎么处置

`python scripts/zotero_lib.py check --db <db>` 输出：

```json
{"n_top_items": 4, "n_all": 7,
 "summary": {"standalone_attachment": 1, "standalone_note": 1, "missing_file": 2,
             "duplicate_doi": 1, "duplicate_title": 0, "missing_fields": 1,
             "no_attachment": 3, "no_note": 4},
 "issues": [...]}
```

| type | 含义 | 处置 |
|---|---|---|
| `standalone_attachment` | 附件没有父条目（parentItemID 空） | 若 case 要求「附件归到条目」，按 DOI/标题匹配父条目后 `attach` 或手工 `update itemAttachments set parentItemID=?`；匹配不上就留着并记 uncertainty |
| `orphan_attachment` / `orphan_note` | 父 key 不在顶层条目里 | 同上；可能是父条目被删或结构异常，记 uncertainty |
| `missing_file` | 附件路径不存在 | 报告；若 case 给了新路径就重挂 |
| `duplicate_doi` | 多个条目同 DOI | 选信息最全的一条 `merge` 其余 |
| `duplicate_title` | 多个条目同标题 | 先看是否 DOI 相同（同 → 合并）；不同 → 不合并，记 uncertainty |
| `missing_fields` | 缺 title/date/DOI/creators | 按来源优先级补；补不到记 uncertainty |
| `no_attachment` / `no_note` | 条目没有附件/笔记 | 只在 case 要求时为它们补；否则是信息项，不用处理 |

**check 的前后对比**就是「我改善了什么」的证据：

- before：`summary` 里有 `duplicate_doi: 1`、`standalone_attachment: 1`
- after：`duplicate_doi: 0`、`standalone_attachment: 0`

把 `before` / `after` 两个 `summary` 都写进 `result.verification`。

## 不要误读

- `no_note` 为 4 不代表要写 4 条笔记——只有当任务要求写笔记时才补。
- `missing_fields` 里 DOI 缺失是常见状态，**不是每个都要补**：只有能从来源找到才写。
- `n_all` 包含 note/attachment 条目；`n_top_items` 才是「文献条目」数。
