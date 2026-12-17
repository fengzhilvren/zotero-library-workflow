#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zotero_edit.py -- transactional writes into a Zotero library (SQLite), stdlib only.

Run `zotero_lib.py backup` first.  Every command runs inside one transaction and
prints a JSON result; on any error it rolls back and exits 1.

Commands (all take --db <path/zotero.sqlite>):
    new-item   --type journalArticle --field "title=..." [--field "DOI=..."]...
               [--creator "Last, First"] [--creator "Last, First"] [--tag t]...
    import-ris --file refs.ris [--collection "Name"] [--tag-prefix ""]
    import-json --file records.json [--collection "Name"]
    set-field  --key ABCD1234 --field DOI --value 10.1/xyz
    add-tag    --key ABCD1234 --tag "to-read" [--tag "..."]
    add-note   --key ABCD1234 --text-file note.html [--title "Reading note"]
    attach     --key ABCD1234 --file paper.pdf
    merge      --keep ABCD1234 --drop WXYZ5678

Notes
  * keys are the 8-char Zotero item keys shown by `zotero_lib.py dump/check`.
  * if the library has a different schema (missing tables/columns) the command
    fails loudly with a message instead of half-writing.
"""
import argparse
import datetime
import io
import json
import os
import re
import sqlite3
import sys

KEYCHARS = "23456789ABCDEFGHIJKLMNPQRSTUVWXYZ"
RIS_TYPE = {"JOUR": "journalArticle", "BOOK": "book", "CHAP": "bookSection",
            "CONF": "conferencePaper", "CPAPER": "conferencePaper", "THES": "thesis",
            "RPRT": "report", "ELEC": "webpage", "GEN": "document", "PAT": "patent",
            "MANSCPT": "manuscript", "NEWS": "newspaperArticle", "MGZN": "magazineArticle"}


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(path, readonly=False):
    if readonly:
        import urllib.parse
        con = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(os.path.abspath(path)), uri=True, timeout=5)
    else:
        con = sqlite3.connect(path, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def cols(con, table):
    return [r[1] for r in con.execute("pragma table_info(%s)" % table)]


def tables(con):
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def need(con, *tabs):
    miss = [t for t in tabs if t not in tables(con)]
    if miss:
        raise RuntimeError("library schema is missing table(s): %s" % ", ".join(miss))


def next_id(con, table, col):
    r = con.execute("select coalesce(max(%s), 0) from %s" % (col, table)).fetchone()
    return int(r[0]) + 1


def gen_key(con):
    import random
    while True:
        k = "".join(random.choice(KEYCHARS) for _ in range(8))
        if not con.execute("select 1 from items where key = ?", (k,)).fetchone():
            return k


def library_id(con):
    try:
        if "libraries" in tables(con):
            r = con.execute("select libraryID from libraries order by libraryID limit 1").fetchone()
            if r:
                return int(r[0])
    except Exception:
        pass
    return 1


def item_type_id(con, name):
    need(con, "itemTypes")
    r = con.execute("select itemTypeID from itemTypes where lower(typeName) = lower(?)", (name,)).fetchone()
    if r:
        return int(r[0])
    con.execute("insert into itemTypes (typeName) values (?)", (name,))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def field_id(con, name):
    need(con, "fields")
    r = con.execute("select fieldID from fields where fieldName = ?", (name,)).fetchone()
    if r:
        return int(r[0])
    con.execute("insert into fields (fieldName) values (?)", (name,))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def value_id(con, value):
    need(con, "itemDataValues")
    r = con.execute("select valueID from itemDataValues where value = ?", (value,)).fetchone()
    if r:
        return int(r[0])
    con.execute("insert into itemDataValues (value) values (?)", (value,))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def creator_type_id(con, ctype="author"):
    if "creatorTypes" not in tables(con):
        return 1
    r = con.execute("select creatorTypeID from creatorTypes where lower(creatorType) = lower(?)", (ctype,)).fetchone()
    if r:
        return int(r[0])
    r = con.execute("select creatorTypeID from creatorTypes order by creatorTypeID limit 1").fetchone()
    return int(r[0]) if r else 1


def creator_id(con, first, last, field_mode):
    need(con, "creators")
    r = con.execute("select creatorID from creators where ifnull(firstName,'') = ? and ifnull(lastName,'') = ? "
                    "and fieldMode = ?", (first, last, field_mode)).fetchone()
    if r:
        return int(r[0])
    con.execute("insert into creators (firstName, lastName, fieldMode) values (?, ?, ?)", (first, last, field_mode))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def tag_id(con, name):
    need(con, "tags")
    r = con.execute("select tagID from tags where name = ?", (name,)).fetchone()
    if r:
        return int(r[0])
    con.execute("insert into tags (name) values (?)", (name,))
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def item_rowid(con, key):
    r = con.execute("select itemID from items where key = ?", (key,)).fetchone()
    if not r:
        raise RuntimeError("no item with key %s" % key)
    return int(r[0])


def split_name(s):
    s = s.strip()
    if "," in s:
        last, first = s.split(",", 1)
        return first.strip(), last.strip(), 0
    parts = s.split()
    if len(parts) == 1:
        return "", parts[0], 1
    return " ".join(parts[:-1]), parts[-1], 0


def create_item(con, item_type, fields, creators=None, tags=None, key=None):
    need(con, "items")
    iid = next_id(con, "items", "itemID")
    key = key or gen_key(con)
    cols_ = cols(con, "items")
    row = {"itemID": iid, "itemTypeID": item_type_id(con, item_type), "key": key,
           "dateAdded": now(), "dateModified": now(), "clientDateModified": now(),
           "libraryID": library_id(con), "version": 0, "synced": 0}
    row = {k: v for k, v in row.items() if k in cols_}
    con.execute("insert into items (%s) values (%s)" % (", ".join(row), ", ".join("?" * len(row))),
                tuple(row.values()))
    for f, v in (fields or {}).items():
        if v is None or str(v).strip() == "":
            continue
        con.execute("insert or ignore into itemData (itemID, fieldID, valueID) values (?, ?, ?)",
                    (iid, field_id(con, f), value_id(con, str(v))))
    for c in (creators or []):
        first, last, fm = split_name(c) if isinstance(c, str) else c
        con.execute("insert into itemCreators (itemID, creatorID, creatorTypeID, orderIndex) values (?, ?, ?, ?)",
                    (iid, creator_id(con, first, last, fm), creator_type_id(con, "author"),
                     con.execute("select count(*) from itemCreators where itemID = ?", (iid,)).fetchone()[0]))
    for t in (tags or []):
        con.execute("insert or ignore into itemTags (itemID, tagID, type) values (?, ?, ?)",
                    (iid, tag_id(con, t), 0)) if "type" in cols(con, "itemTags") \
            else con.execute("insert or ignore into itemTags (itemID, tagID) values (?, ?)", (iid, tag_id(con, t)))
    return iid, key


def set_field(con, key, field, value):
    need(con, "itemData")
    iid = item_rowid(con, key)
    fid = field_id(con, field)
    vid = value_id(con, str(value))
    r = con.execute("select valueID from itemData where itemID = ? and fieldID = ?", (iid, fid)).fetchone()
    if r:
        con.execute("update itemData set valueID = ? where itemID = ? and fieldID = ?", (vid, iid, fid))
    else:
        con.execute("insert into itemData (itemID, fieldID, valueID) values (?, ?, ?)", (iid, fid, vid))
    if "dateModified" in cols(con, "items"):
        con.execute("update items set dateModified = ? where itemID = ?", (now(), iid))
    return {"key": key, "field": field, "value": str(value)}


def add_tags(con, key, tags):
    need(con, "itemTags")
    iid = item_rowid(con, key)
    added = []
    for t in tags:
        if "type" in cols(con, "itemTags"):
            con.execute("insert or ignore into itemTags (itemID, tagID, type) values (?, ?, ?)",
                        (iid, tag_id(con, t), 0))
        else:
            con.execute("insert or ignore into itemTags (itemID, tagID) values (?, ?)", (iid, tag_id(con, t)))
        added.append(t)
    return {"key": key, "tags_added": added}


def add_note(con, key, note_html, title=None):
    need(con, "itemNotes")
    parent = item_rowid(con, key)
    iid, nkey = create_item(con, "note", {})
    t = title or re.sub(r"<[^>]+>", " ", note_html).strip()[:60]
    con.execute("insert into itemNotes (itemID, parentItemID, note, title) values (?, ?, ?, ?)",
                (iid, parent, note_html, t))
    return {"key": key, "note_key": nkey, "note_itemID": iid, "title": t}


def attach_file(con, key, path, content_type=None):
    need(con, "itemAttachments")
    if not os.path.exists(path):
        raise RuntimeError("attachment file not found: %s" % path)
    parent = item_rowid(con, key)
    ct = content_type or ("application/pdf" if path.lower().endswith(".pdf") else "application/octet-stream")
    iid, akey = create_item(con, "attachment", {"title": os.path.basename(path)})
    con.execute("insert into itemAttachments (itemID, parentItemID, linkMode, contentType, path) "
                "values (?, ?, ?, ?, ?)", (iid, parent, 2, ct, os.path.abspath(path)))
    if "dateModified" in cols(con, "items"):
        con.execute("update items set dateModified = ? where itemID = ?", (now(), parent))
    return {"key": key, "attachment_key": akey, "path": os.path.abspath(path), "linkMode": 2}


def merge(con, keep_key, drop_key):
    need(con, "items")
    keep = item_rowid(con, keep_key)
    drop = item_rowid(con, drop_key)
    out = {"keep": keep_key, "drop": drop_key, "repointed": {}}
    for tab, col in (("itemAttachments", "parentItemID"), ("itemNotes", "parentItemID")):
        if tab in tables(con) and col in cols(con, tab):
            cur = con.execute("update %s set %s = ? where %s = ?" % (tab, col, col), (keep, drop))
            out["repointed"][tab] = cur.rowcount
    if "itemTags" in tables(con) and "tags" in tables(con):
        for r in con.execute("select tagID from itemTags where itemID = ?", (drop,)).fetchall():
            if "type" in cols(con, "itemTags"):
                con.execute("insert or ignore into itemTags (itemID, tagID, type) values (?, ?, 0)", (keep, r[0]))
            else:
                con.execute("insert or ignore into itemTags (itemID, tagID) values (?, ?)", (keep, r[0]))
    if "collectionItems" in tables(con):
        for r in con.execute("select collectionID from collectionItems where itemID = ?", (drop,)).fetchall():
            try:
                con.execute("insert or ignore into collectionItems (collectionID, itemID) values (?, ?)",
                            (r[0], keep))
            except Exception:
                pass
    if "deletedItems" in tables(con):
        con.execute("insert or ignore into deletedItems (itemID, dateDeleted) values (?, ?)", (drop, now()))
    else:
        con.execute("delete from items where itemID = ?", (drop,))
    return out


def import_ris(con, path, collection=None, tag_prefix=""):
    need(con, "items", "itemData", "itemTypes")
    recs, cur = [], {}
    with io.open(path, "r", encoding="utf-8-sig", errors="replace") as f:
        last_tag = None
        for line in f:
            line = line.rstrip("\n").rstrip("\r")
            m = re.match(r"^([A-Z][A-Z0-9])  - ?(.*)$", line)
            if not m:
                if last_tag and line.strip():
                    cur[last_tag][-1] += " " + line.strip()
                continue
            tag, val = m.group(1), m.group(2).strip()
            last_tag = tag
            if tag == "TY":
                cur = {"TY": val, "AU": [], "TI": [], "KW": []}
            elif tag == "ER":
                recs.append(cur)
                cur = {}
            elif tag in ("AU", "A1"):
                cur.setdefault("AU", []).append(val)
            elif tag in ("TI", "T1"):
                cur.setdefault("TI", []).append(val)
            elif tag == "KW":
                cur.setdefault("KW", []).append(val)
            else:
                cur[tag] = cur.get(tag, []) + [val] if isinstance(cur.get(tag), list) else val
    return import_records(con, [_ris_to_record(r) for r in recs], collection, tag_prefix)


def _ris_to_record(r):
    def g(k):
        v = r.get(k)
        if isinstance(v, list):
            return v[0] if v else ""
        return v or ""
    pages = " ".join(x for x in [g("SP"), g("EP")] if x)
    return {"itemType": RIS_TYPE.get(g("TY").upper(), "document"),
            "fields": {"title": g("TI"), "date": g("PY") or g("Y1") or g("DA"),
                       "publicationTitle": g("JO") or g("JF") or g("T2"),
                       "volume": g("VL"), "issue": g("IS"), "pages": pages,
                       "DOI": g("DO"), "ISSN": g("SN"), "abstractNote": g("AB"),
                       "url": g("UR"), "publisher": g("PB"), "language": g("LA")},
            "creators": r.get("AU", []), "tags": r.get("KW", [])}


def norm_record(rec):
    """Accept several JSON shapes and map them onto Zotero field names."""
    fields, creators, tags = {}, [], []
    src = rec.get("fields") if isinstance(rec.get("fields"), dict) else rec
    fmap = {"title": "title", "题名": "title", "标题": "title",
            "doi": "DOI", "DOI": "DOI",
            "date": "date", "year": "date", "年份": "date", "published": "date",
            "journal": "publicationTitle", "container-title": "publicationTitle",
            "publicationTitle": "publicationTitle", "期刊": "publicationTitle",
            "volume": "volume", "issue": "issue", "pages": "pages",
            "issn": "ISSN", "ISSN": "ISSN", "isbn": "ISBN", "abstract": "abstractNote",
            "abstractNote": "abstractNote", "url": "url", "publisher": "publisher",
            "language": "language", "type": None, "itemType": None}
    for k, v in src.items():
        if isinstance(v, (str, int, float)) and str(v).strip():
            f = fmap.get(k)
            if f:
                fields[f] = str(v).strip()
    au = src.get("authors") or src.get("creators") or src.get("author") or []
    if isinstance(au, str):
        au = [x.strip() for x in re.split(r";|；", au) if x.strip()]
    for a in au:
        if isinstance(a, str):
            creators.append(a)
        elif isinstance(a, dict):
            last = a.get("family") or a.get("last") or a.get("lastName") or a.get("name") or ""
            first = a.get("given") or a.get("first") or a.get("firstName") or ""
            creators.append("%s, %s" % (last, first) if first else last)
    kw = src.get("tags") or src.get("keywords") or src.get("KW") or []
    if isinstance(kw, str):
        kw = [x.strip() for x in re.split(r"[;,；，]", kw) if x.strip()]
    for k in kw:
        tags.append(k.get("tag") if isinstance(k, dict) else str(k))
    itype = src.get("itemType") or rec.get("itemType") or "journalArticle"
    return {"itemType": itype, "fields": fields, "creators": creators, "tags": tags}


def import_records(con, recs, collection=None, tag_prefix=""):
    created = []
    for r in recs:
        r = norm_record(r) if not (isinstance(r, dict) and "itemType" in r and "fields" in r) else r
        tags = [tag_prefix + t for t in (r.get("tags") or []) if t]
        # idempotency: same DOI -> skip
        doi = (r.get("fields") or {}).get("DOI")
        if doi:
            row = con.execute("select i.key as ikey from items i join itemData d on d.itemID=i.itemID "
                              "join fields f on f.fieldID=d.fieldID join itemDataValues v on v.valueID=d.valueID "
                              "where f.fieldName='DOI' and v.value = ?", (doi,)).fetchone() if "fields" in tables(con) else None
            if row:
                created.append({"key": row["ikey"], "skipped": "duplicate DOI"})
                continue
        iid, key = create_item(con, r.get("itemType") or "journalArticle", r.get("fields") or {},
                               r.get("creators") or [], tags)
        created.append({"key": key, "itemID": iid, "title": (r.get("fields") or {}).get("title", "")[:60]})
    return created


def _with_tx(db, fn):
    con = connect(db)
    try:
        con.execute("begin immediate")
        out = fn(con)
        con.commit()
        return out
    except Exception as e:
        try:
            con.rollback()
        except Exception:
            pass
        raise
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")

    def add(name, *opts):
        p = sub.add_parser(name)
        p.add_argument("--db", required=True)
        for o in opts:
            p.add_argument(o[0], **o[1])
        return p

    p = add("new-item", ("--type", dict(default="journalArticle")),
            ("--field", dict(action="append", default=[])), ("--creator", dict(action="append", default=[])),
            ("--tag", dict(action="append", default=[])), ("--collection", dict(default=None)))
    p = add("import-ris", ("--file", dict(required=True)), ("--collection", dict(default=None)))
    p = add("import-json", ("--file", dict(required=True)), ("--collection", dict(default=None)))
    p = add("set-field", ("--key", dict(required=True)), ("--field", dict(required=True)),
            ("--value", dict(required=True)))
    p = add("add-tag", ("--key", dict(required=True)), ("--tag", dict(action="append", required=True)))
    p = add("add-note", ("--key", dict(required=True)), ("--text-file", dict(required=True)),
            ("--title", dict(default=None)))
    p = add("attach", ("--key", dict(required=True)), ("--file", dict(required=True)))
    p = add("merge", ("--keep", dict(required=True)), ("--drop", dict(required=True)))
    args = ap.parse_args(argv)

    try:
        if args.cmd == "new-item":
            fields = {}
            for kv in args.field:
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    fields[k.strip()] = v.strip()
            out = _with_tx(args.db, lambda c: (lambda r: {"itemID": r[0], "key": r[1]})(
                create_item(c, args.type, fields, args.creator, args.tag)))
        elif args.cmd == "import-ris":
            out = _with_tx(args.db, lambda c: import_ris(c, args.file, args.collection))
        elif args.cmd == "import-json":
            with io.open(args.file, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            recs = data if isinstance(data, list) else (data.get("records") or data.get("items") or [data])
            out = _with_tx(args.db, lambda c: import_records(c, recs, args.collection))
        elif args.cmd == "set-field":
            out = _with_tx(args.db, lambda c: set_field(c, args.key, args.field, args.value))
        elif args.cmd == "add-tag":
            out = _with_tx(args.db, lambda c: add_tags(c, args.key, args.tag))
        elif args.cmd == "add-note":
            with io.open(args.text_file, "r", encoding="utf-8") as f:
                html = f.read()
            out = _with_tx(args.db, lambda c: add_note(c, args.key, html, args.title))
        elif args.cmd == "attach":
            out = _with_tx(args.db, lambda c: attach_file(c, args.key, args.file))
        elif args.cmd == "merge":
            out = _with_tx(args.db, lambda c: merge(c, args.keep, args.drop))
        else:
            ap.print_help()
            return 2
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
