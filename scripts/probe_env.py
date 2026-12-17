#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_env.py -- discover the Zotero runtime before touching anything.

Usage:
    python scripts/probe_env.py [--input /input] [--out /app/work/env.json]

Prints / writes a JSON report:
  * input files and the key structure of case.json (keys + scalar values only)
  * candidate Zotero library databases (zotero.sqlite) with their table lists
  * available Zotero SDK / CLI / local HTTP API endpoints
  * available document tools (pdftotext, tesseract, playwright, chromium ...)
  * importable python modules that matter (fitz, pypdf, pytesseract, PIL ...)

Nothing is modified.  Run this first, then plan.
"""
import argparse
import glob
import json
import os
import socket
import subprocess
import sys

SKIP_DIRS = {"node_modules", ".git", "__pycache__", "site-packages", "dist-packages", ".cache",
             ".venv", "venv", "proc", "sys", "dev", "run", "lib", "lib64", "usr", "var"}
ROOTS = ["/input", "/data", "/app", "/workspace", "/home", "/root", "/tmp", "/srv", "/opt", "."]
PORTS = [23119, 23125, 23120, 8080, 8000, 5000]
BINARIES = ["pdftotext", "pdfinfo", "pdftoppm", "tesseract", "soffice", "libreoffice", "pandoc",
            "node", "npm", "chromium", "chromium-browser", "google-chrome", "playwright",
            "zotero", "zotero-cli", "sqlite3"]
MODULES = ["sqlite3", "fitz", "pdfplumber", "pypdf", "PyPDF2", "pdfminer", "pytesseract", "PIL",
           "requests", "httpx", "pyzotero", "zotero", "pandas", "numpy", "docx", "rispy",
           "bibtexparser", "bs4", "lxml", "yaml"]


def walk_find_db(limit_depth=5):
    found = []
    for root in ROOTS:
        if not os.path.isdir(root):
            continue
        base = os.path.abspath(root)
        base_depth = base.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".")]
            if dirpath.rstrip(os.sep).count(os.sep) - base_depth >= limit_depth:
                dirnames[:] = []
            for fn in filenames:
                low = fn.lower()
                if low == "zotero.sqlite" or (low.startswith("zotero") and low.endswith(".sqlite")) \
                        or low == "zotero.sqlite.bak":
                    p = os.path.join(dirpath, fn)
                    if p not in found:
                        found.append(p)
    return found


def sqlite_tables(path):
    try:
        import sqlite3
        uri = "file:%s?mode=ro&immutable=1" % path.replace("?", "%3F").replace("#", "%23")
        con = sqlite3.connect(uri, uri=True, timeout=3)
        cur = con.execute("select name from sqlite_master where type='table' order by name")
        tables = [r[0] for r in cur.fetchall()]
        con.close()
        return tables
    except Exception as e:
        return ["ERROR: %s" % e]


def port_open(host, port, timeout=0.4):
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def http_probe(port):
    try:
        import urllib.request
        url = "http://127.0.0.1:%d/api/users/0/items?limit=1&format=json" % port
        with urllib.request.urlopen(url, timeout=1.5) as r:
            body = r.read(300).decode("utf-8", "replace")
            return {"ok": True, "status": r.status, "head": body[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:120]}


def module_ok(name):
    try:
        __import__(name)
        return True
    except Exception:
        return False


def bin_ok(name):
    try:
        import shutil
        return bool(shutil.which(name))
    except Exception:
        return False


def summarise_case(path):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                return {"raw_head": f.read(800)}
        except Exception as e:
            return {"error": str(e)}
    out = {"type": type(data).__name__}
    if isinstance(data, dict):
        out["keys"] = list(data.keys())
        scal = {}
        lists = {}
        for k, v in data.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                s = str(v)
                scal[k] = s[:300] + ("..." if len(s) > 300 else "")
            elif isinstance(v, list):
                lists[k] = {"len": len(v), "first_type": type(v[0]).__name__ if v else None,
                            "first_keys": list(v[0].keys())[:12] if v and isinstance(v[0], dict) else None}
        out["scalars"] = scal
        out["lists"] = lists
    elif isinstance(data, list):
        out["len"] = len(data)
        out["first_keys"] = list(data[0].keys())[:12] if data and isinstance(data[0], dict) else None
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", default="/input")
    ap.add_argument("--out", default="/app/work/env.json")
    args = ap.parse_args(argv)

    rep = {"input_dir": args.input, "input_exists": os.path.isdir(args.input)}
    files = []
    if os.path.isdir(args.input):
        for dirpath, dirnames, filenames in os.walk(args.input):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                p = os.path.join(dirpath, fn)
                try:
                    sz = os.path.getsize(p)
                except Exception:
                    sz = -1
                files.append({"path": p, "size": sz})
    rep["input_files"] = files[:200]

    cj = None
    for p in [os.path.join(args.input, "case.json"), os.path.join(args.input, "input.json")]:
        if os.path.isfile(p):
            cj = p
            break
    if cj is None:
        hits = glob.glob(os.path.join(args.input, "*.json"))
        cj = hits[0] if hits else None
    rep["case_json_path"] = cj
    rep["case_json"] = summarise_case(cj) if cj else None

    tmd = os.path.join(args.input, "task.md")
    if os.path.isfile(tmd):
        try:
            with open(tmd, "r", encoding="utf-8", errors="replace") as f:
                rep["task_md_head"] = f.read(1200)
        except Exception as e:
            rep["task_md_head"] = "ERR %s" % e

    dbs = []
    for p in walk_find_db():
        dbs.append({"path": p, "size": os.path.getsize(p) if os.path.exists(p) else None,
                    "tables": sqlite_tables(p)[:60]})
    rep["zotero_databases"] = dbs

    envvars = {k: v for k, v in os.environ.items()
               if "ZOTERO" in k.upper() or "LIBRARY" in k.upper()}
    rep["env_vars"] = envvars

    ports = {}
    for port in PORTS:
        if port_open("127.0.0.1", port):
            ports[port] = http_probe(port)
    rep["http_ports"] = ports

    rep["python_modules"] = {m: module_ok(m) for m in MODULES}
    rep["binaries"] = {b: bin_ok(b) for b in BINARIES}
    rep["cwd"] = os.getcwd()
    rep["uid"] = os.getuid() if hasattr(os, "getuid") else None
    rep["writable_dirs"] = {d: os.access(d, os.W_OK) for d in ["/app", "/app/work", "/app/output",
                                                               args.input, "/tmp"]}

    if args.out:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(rep, f, ensure_ascii=False, indent=2)
        except Exception as e:
            sys.stderr.write("cannot write %s: %s\n" % (args.out, e))

    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
