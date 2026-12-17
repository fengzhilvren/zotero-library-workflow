# Zotero SQLite 结构与手工兜底

## 1. 主表（真实 Zotero 7/8 及其兼容库）

| 表 | 关键列 | 用途 |
|---|---|---|
| `items` | itemID, itemTypeID, key, dateAdded, dateModified, libraryID, version, synced | 所有条目（含 note / attachment） |
| `itemTypes` | itemTypeID, typeName | journalArticle / book / note / attachment / patent … |
| `itemData` | itemID, fieldID, valueID | 条目字段三元组 |
| `fields` | fieldID, fieldName | title / date / DOI / publicationTitle / volume / issue / pages / ISSN / abstractNote / url … |
| `itemDataValues` | valueID, value | 字段值字符串 |
| `creators` / `itemCreators` / `creatorTypes` | firstName, lastName, fieldMode, creatorTypeID, orderIndex | 作者 |
| `tags` / `itemTags` | tagID, name, type | 标签 |
| `itemNotes` | itemID, parentItemID, note, title | 子笔记（parentItemID 指向父条目） |
| `itemAttachments` | itemID, parentItemID, linkMode, contentType, path | 附件（linkMode 0=导入副本，2=链接文件） |
| `collections` / `collectionItems` | collectionID, collectionName, key | 分类 |
| `deletedItems` | itemID, dateDeleted | 回收站（软删除） |
| `libraries` | libraryID, type, editable, filesEditable | 库 |

本包脚本只用 **标准库 sqlite3**，写操作在一个事务里完成；遇到缺表/缺列会报错退出而不是半写。

## 2. 库可能不是标准 Zotero 结构

`probe_env.py` 的 `zotero_databases[].tables` 列出实际表名。若表名/列名不同：

- 先 `zotero_lib.py dump` 看 `items` 与 `counts` 是否为空——空说明结构不同，按实际表写查询。
- 最小可用集：`items` + `itemTypes`（或一个 itemType 列）就能读；写不了字段就退化为「只读 + 报告」并把原因写进 `uncertainties`。
- 若环境提供 Zotero SDK / 本地 API（`probe_env.py` 的 `python_modules.zotero` / `http_ports.23119`），优先用它读写。

## 3. 从备份恢复

```bash
cp /app/work/backup/zotero.sqlite <db_path>
# 若原库有 -wal / -shm / -journal，一起复制回同目录，并删除旧 -wal/-shm
```

恢复后重新 dump 一次确认 `n_items` 回到 before。

## 4. 手工 SQL 兜底（脚本失败时）

```python
import sqlite3
con = sqlite3.connect("/path/zotero.sqlite")
con.execute("begin immediate")
# 例：把条目 key=CCCC3333 的 DOI 设为 10.1000/gamma
fid = con.execute("select fieldID from fields where fieldName='DOI'").fetchone()[0]
vid = con.execute("insert into itemDataValues(value) values ('10.1000/gamma') returning valueID").fetchone()[0]
iid = con.execute("select itemID from items where key='CCCC3333'").fetchone()[0]
con.execute("insert or replace into itemData(itemID, fieldID, valueID) values (?,?,?)", (iid, fid, vid))
con.commit()
```

原则：**先 begin immediate；只碰目标行；提交前 dump 看一遍。**

## 5. 附件挂接的两种 linkMode

- `linkMode = 2`（链接文件）：`path` 存绝对路径，不复制文件。本包 `attach` 默认用这个——省空间、不产生副本。
- `linkMode = 0`（导入副本）：真实 Zotero 会把文件复制到 `storage/<key>/<file>`，`path` 存 `storage:file.pdf`。若评测要求「导入副本」，需要自己复制文件到 `storage/<attachment key>/` 并写 `path='storage:<filename>'`。
- 拿不准时：看 task.md 要求；没有要求就用 linkMode 2 并在 `uncertainties` 说明。
