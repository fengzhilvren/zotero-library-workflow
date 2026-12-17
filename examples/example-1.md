# 示例 1（合成样例，非官方固定案例）：一次完整运行

> 说明：这是本机自建的一个 Zotero 结构 SQLite 库（4 个文献条目 + 1 个孤立附件 + 1 条孤立笔记 + 1 个重复 DOI），用来验证本包脚本的端到端链路；不是官方隐藏案例。

## 1. 起点（`zotero_lib.py dump` / `check`）

```
n_items = 7   counts: journalArticle 4, attachment 2, note 1
check summary: standalone_attachment 1, standalone_note 1, missing_file 2,
               duplicate_doi 1, missing_fields 1
```

库里有：
- `AAAA1111` Alpha study（DOI 10.1000/alpha，有附件）
- `BBBB2222` Beta study（DOI 也是 10.1000/alpha → 重复）
- `CCCC3333` Gamma report（缺 DOI、缺作者）
- `DDDD4444` Delta trial（DOI 10.1000/delta）
- 孤立附件 `EEEE5555`、孤立笔记 `FFFF6666`

## 2. 输入材料

- `refs.ris`：Epsilon randomized trial（DOI 10.1000/epsilon）+ Zeta handbook
- `recs.json`：Eta observational study（DOI 10.1000/eta）+ Epsilon（重复 DOI）
- `paper.pdf`、`note.html`

## 3. 执行（`zotero_edit.py`）

| 步 | 命令 | 结果 |
|---|---|---|
| 1 | `import-ris --file refs.ris` | 新增 `8P9RVHET`（Epsilon）、`DTZ5S7FQ`（Zeta） |
| 2 | `import-json --file recs.json` | 新增 `E8SIFRK9`（Eta），Epsilon 因重复 DOI **skip** |
| 3 | `set-field --key CCCC3333 --field DOI --value 10.1000/gamma` | DOI 写入 |
| 4 | `add-tag --key AAAA1111 --tag to-read --tag meta-analysis` | 2 个标签 |
| 5 | `add-note --key AAAA1111 --text-file note.html` | 子笔记 `BRU4UUVC` |
| 6 | `attach --key AAAA1111 --file paper.pdf` | 附件 `9CVAERD4`，parentKey = AAAA1111 |
| 7 | `merge --keep DDDD4444 --drop BBBB2222` | 被合并条目标记 `deletedItems` |

## 4. 核对（`dump` + `diff` + `check`）

```
added:  9CVAERD4, BRU4UUVC, 8P9RVHET, DTZ5S7FQ, E8SIFRK9
changed: AAAA1111 (tags), CCCC3333 (DOI)
deleted: BBBB2222（标记删除）
after counts: journalArticle 6, attachment 3, note 2, book 1
```

## 5. 对应的 `result.json` 片段

```json
"actions": [
  {"step": 1, "op": "import-ris", "target": "/input/materials/refs.ris",
   "detail": {"added": ["8P9RVHET", "DTZ5S7FQ"]}, "source": "refs.ris"},
  {"step": 3, "op": "set-field", "target": "CCCC3333",
   "detail": {"field": "DOI", "before": null, "after": "10.1000/gamma"},
   "source": "gamma.pdf p.1 \"doi:10.1000/gamma\""}
]
```

## 6. 这条链路验证了什么

- 写入都是事务，失败自动回滚（`import-ris` 的重复 DOI 查询 bug 就是在这一步发现并修掉的）；
- 幂等：`import-json` 遇到已存在的 DOI 不会建重复条目；
- 只读：`zotero_lib.py` 全程以 `mode=ro&immutable=1` 打开库；
- 备份/恢复：`backup` 复制主库及 `-wal/-shm/-journal`。
