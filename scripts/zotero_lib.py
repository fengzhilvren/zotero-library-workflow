#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""zotero_lib.py -- read, check and diff a Zotero library (SQLite), stdlib only.

Usage:
    python scripts/zotero_lib.py find
    python scripts/zotero_lib.py dump   --db /path/zotero.sqlite --out /app/work/lib_before.json
    python scripts/zotero_lib.py check  --db /path/zotero.sqlite [--json]
    python scripts/zotero_lib.py diff   --before a.json --after b.json
    python scripts/zotero_lib.py backup --db /path/zotero.sqlite --out /app/work/backup

The schema is read with PRAGMA / sqlite_master lookups, so missing tables or
columns (older or mocked libraries) degrade to empty sections instead of
crashing.  This module never writes to the database.
"""
import argparse
import datetime
import glob
import io
import json
import os
import shutil
import sqlite3
import sys
import urllib.parse

DB_NAMES = ("zotero.sqlite", "zotero.sqlite3", "zotero.sqlite.bak", "library.sqlite")


def find_dbs(roots=None, max_depth=5):
    roots = roots or ["/input", "/data", "/app", "/workspace", "/home", "/root", "/tmp", "/srv", "/opt", "."]
    out = []
    skip = {"node_modules", ".git", "__pycache__", "site-packages", ".cache", ".venv", "venv"}
    for root in roots:
        if not os.path.isdir(root):
            continue
        base = os.path.abspath(root)
        bd = base.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
            if dirpath.rstrip(os.sep).count(os.sep) - bd >= max_depth:
                dirnames[:] = []
            for fn in filenames:
                low = fn.lower()
                if low in DB_NAMES or (low.startswith("zotero") and low.endswith((".sqlite", ".sqlite3"))):
                    p = os.path.join(dirpath, fn)
                    if p not in out:
                        out.append(p)
    return out


def open_ro(path):
    uri = "file:%s?mode=ro&immutable=1" % urllib.parse.quote(os.path.abspath(path))
    con = sqlite3.connect(uri, uri=True, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def _tables(con):
    return {r[0] for r in con.execute("select name from sqlite_master where type='table'")}


def _cols(con, t):
    try:
        return [r[1] for r in con.execute("pragma table_info(%s)" % t)]
    except Exception:
        return []


def _q(con, sql, args=()):
    try:
        return [dict(r) for r in con.execute(sql, args)]
    except Exception:
        return []


def read_library(path):
    con = open_ro(path)
    tabs = _tables(con)
    lib = {"db_path": os.path.abspath(path), "taken_at": datetime.datetime.now().isoformat(timespec="seconds"),
           "tables": sorted(tabs), "items": {}, "collections": [], "n_items": 0, "counts": {}}

    if "items" not in tabs:
        lib["error"] = "no items table"
        con.close()
        return lib

    it_type = "itemTypes" if "itemTypes" in tabs else None
    rows = _q(con, "select i.itemID, i.key, i.itemTypeID from items i") if it_type is None else \
        _q(con, "select i.itemID, i.key, it.typeName as itemType from items i "
                "left join itemTypes it on i.itemTypeID = it.itemTypeID")
    item_cols = _cols(con, "items")
    extra_cols = [c for c in ("dateAdded", "dateModified", "libraryID", "version", "clientDateModified") if c in item_cols]
    if extra_cols and rows:
        r2 = _q(con, "select itemID, %s from items" % ", ".join(extra_cols))
        m = {r["itemID"]: r for r in r2}
        for r in rows:
            r.update(m.get(r["itemID"], {}))

    deleted = {r["itemID"] for r in _q(con, "select itemID from deletedItems")} if "deletedItems" in tabs else set()

    fields = {}
    if {"itemData", "fields", "itemDataValues"} <= tabs:
        for r in _q(con, "select d.itemID, f.fieldName as name, v.value as value from itemData d "
                        "join fields f on d.fieldID = f.fieldID "
                        "join itemDataValues v on d.valueID = v.valueID"):
            fields.setdefault(r["itemID"], {})[r["name"]] = r["value"]

    creators = {}
    if {"itemCreators", "creators"} <= tabs:
        ct = "left join creatorTypes ct on ic.creatorTypeID = ct.creatorTypeID" if "creatorTypes" in tabs else ""
        sel = "ct.creatorType as creatorType" if "creatorTypes" in tabs else "'' as creatorType"
        for r in _q(con, "select ic.itemID, ic.orderIndex, c.firstName, c.lastName, c.fieldMode, %s "
                        "from itemCreators ic join creators c on ic.creatorID = c.creatorID %s "
                        "order by ic.itemID, ic.orderIndex" % (sel, ct)):
            creators.setdefault(r["itemID"], []).append(r)

    tags = {}
    if {"itemTags", "tags"} <= tabs:
        for r in _q(con, "select it.itemID, t.name from itemTags it join tags t on it.tagID = t.tagID"):
            tags.setdefault(r["itemID"], []).append(r["name"])

    notes = {}
    if "itemNotes" in tabs:
        for r in _q(con, "select itemID, parentItemID, title, note from itemNotes"):
            notes.setdefault(r["itemID"], []).append(r)

    attach = {}
    if "itemAttachments" in tabs:
        for r in _q(con, "select itemID, parentItemID, linkMode, contentType, path from itemAttachments"):
            attach.setdefault(r["itemID"], []).append(r)

    colls = {}
    if {"collectionItems", "collections"} <= tabs:
        for r in _q(con, "select ci.itemID, c.collectionName, c.key as ckey, c.collectionID "
                        "from collectionItems ci join collections c on ci.collectionID = c.collectionID"):
            colls.setdefault(r["itemID"], []).append(
                {"collection": r["collectionName"], "key": r["ckey"], "id": r["collectionID"]})

    lib["collections"] = _q(con, "select collectionID, collectionName, key from collections") \
        if "collections" in tabs else []

    key_of = {r["itemID"]: r["key"] for r in rows}
    for r in rows:
        iid = r["itemID"]
        key = r["key"] or ("id_%s" % iid)
        t = (r.get("itemType") or "?").lower()
        rec = {
            "itemID": iid, "key": key, "itemType": r.get("itemType") or "?",
            "deleted": iid in deleted,
            "fields": fields.get(iid, {}),
            "creators": creators.get(iid, []),
            "tags": tags.get(iid, []),
            "collections": colls.get(iid, []),
        }
        if t == "note":
            rec["note"] = (notes.get(iid) or [{}])[0]
            rec["parentKey"] = key_of.get(rec["note"].get("parentItemID")) if rec.get("note") else None
        if t == "attachment":
            rec["attachment"] = (attach.get(iid) or [{}])[0]
            rec["parentKey"] = key_of.get(rec["attachment"].get("parentItemID")) if rec.get("attachment") else None
        lib["items"][key] = rec
    lib["n_items"] = len(lib["items"])
    lib["counts"] = {}
    for r in rows:
        t = (r.get("itemType") or "?").lower()
        lib["counts"][t] = lib["counts"].get(t, 0) + 1
    con.close()
    return lib


def _norm(s):
    return " ".join(str(s or "").lower().split())


def check_library(lib):
    items = {k: v for k, v in lib["items"].items() if not v.get("deleted")}
    top = {k: v for k, v in items.items() if v["itemType"].lower() not in ("note", "attachment")}
    issues = []

    # 1. orphan / standalone attachments and notes
    for k, v in items.items():
        t = v["itemType"].lower()
        if t in ("attachment", "note"):
            if not v.get("parentKey"):
                issues.append({"type": "standalone_" + t, "item": k,
                               "detail": "no parent item (parentItemID empty)"})
            elif v["parentKey"] not in top:
                issues.append({"type": "orphan_" + t, "item": k,
                               "detail": "parent %s is not a top-level item" % v["parentKey"]})

    # 2. attachments whose file path does not exist
    for k, v in items.items():
        if v["itemType"].lower() != "attachment":
            continue
        p = (v.get("attachment") or {}).get("path")
        if p and not p.startswith("storage:") and not os.path.exists(p) and not os.path.exists(os.path.join(os.path.dirname(lib.get("db_path", "")), p)):
            issues.append({"type": "missing_file", "item": k, "detail": p})

    # 3. duplicates: DOI and normalised title
    def group(key_field):
        g = {}
        for k, v in top.items():
            f = v["fields"]
            val = f.get(key_field)
            if val:
                nv = _norm(val)
                if nv:
                    g.setdefault(nv, []).append(k)
        return {kk: vv for kk, vv in g.items() if len(vv) > 1}

    for doi, ks in group("DOI").items():
        issues.append({"type": "duplicate_doi", "value": doi, "items": ks})
    for title, ks in group("title").items():
        issues.append({"type": "duplicate_title", "value": title[:80], "items": ks})

    # 4. missing key fields
    for k, v in top.items():
        f = v["fields"]
        missing = [x for x in ("title", "date") if not f.get(x)]
        if not f.get("DOI"):
            missing.append("DOI")
        if not v.get("creators"):
            missing.append("creators")
        if missing:
            issues.append({"type": "missing_fields", "item": k, "detail": missing,
                           "itemType": v["itemType"]})

    # 5. items without any attachment / note (informational)
    attached = {v.get("parentKey") for v in items.values() if v["itemType"].lower() == "attachment" and v.get("parentKey")}
    noteless = {v.get("parentKey") for v in items.values() if v["itemType"].lower() == "note" and v.get("parentKey")}
    for k in top:
        if k not in attached:
            issues.append({"type": "no_attachment", "item": k})
        if k not in noteless:
            issues.append({"type": "no_note", "item": k})

    summary = {}
    for it in issues:
        summary[it["type"]] = summary.get(it["type"], 0) + 1
    return {"n_top_items": len(top), "n_all": len(items), "summary": summary, "issues": issues}


def diff_library(before, after):
    b = before.get("items", {})
    a = after.get("items", {})
    out = {"added": sorted(set(a) - set(b)), "removed": sorted(set(b) - set(a)), "changed": []}
    for k in sorted(set(a) & set(b)):
        x, y = b[k], a[k]
        ch = []
        for f in sorted(set(x.get("fields", {})) | set(y.get("fields", {}))):
            if x["fields"].get(f) != y["fields"].get(f):
                ch.append({"field": f, "before": x["fields"].get(f), "after": y["fields"].get(f)})
        if sorted(map(str, x.get("tags", []))) != sorted(map(str, y.get("tags", []))):
            ch.append({"field": "tags", "before": x.get("tags"), "after": y.get("tags")})
        if sorted(map(str, x.get("creators", []))) != sorted(map(str, y.get("creators", []))):
            ch.append({"field": "creators", "before": len(x.get("creators", [])), "after": len(y.get("creators", []))})
        if ch:
            out["changed"].append({"key": k, "changes": ch})
    return out


def backup_db(path, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, os.path.basename(path))
    shutil.copy2(path, dst)
    for suf in ("-wal", "-shm", "-journal"):
        if os.path.exists(path + suf):
            shutil.copy2(path + suf, dst + suf)
    return dst


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("find"); p.add_argument("--roots", nargs="*")
    p = sub.add_parser("dump"); p.add_argument("--db", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("check"); p.add_argument("--db", required=True); p.add_argument("--json", action="store_true")
    p = sub.add_parser("diff"); p.add_argument("--before", required=True); p.add_argument("--after", required=True)
    p = sub.add_parser("backup"); p.add_argument("--db", required=True); p.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    if args.cmd == "find":
        print(json.dumps(find_dbs(args.roots), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "dump":
        lib = read_library(args.db)
        os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
        with io.open(args.out, "w", encoding="utf-8") as f:
            json.dump(lib, f, ensure_ascii=False, indent=2)
        print(json.dumps({"out": args.out, "n_items": lib["n_items"], "counts": lib["counts"],
                          "collections": [c.get("collectionName") for c in lib.get("collections", [])]},
                         ensure_ascii=False))
        return 0
    if args.cmd == "check":
        lib = read_library(args.db)
        rep = check_library(lib)
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "diff":
        with io.open(args.before, "r", encoding="utf-8") as f:
            before = json.load(f)
        with io.open(args.after, "r", encoding="utf-8") as f:
            after = json.load(f)
        print(json.dumps(diff_library(before, after), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "backup":
        dst = backup_db(args.db, args.out)
        print(json.dumps({"copied": dst, "size": os.path.getsize(dst)}, ensure_ascii=False))
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
