# -*- coding: utf-8 -*-
"""inspect_db.py — 解密一个数据库副本并列出表结构/行数；可选执行 SQL。

用法: python scripts/inspect_db.py <db副本路径> [--sql "..."] [--table 名] [--limit N]
"""
import argparse
import os
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from wxhook import db as dbmod  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("db")
    ap.add_argument("--sql", default=None)
    ap.add_argument("--table", default=None)
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--schema", action="store_true")
    a = ap.parse_args()
    keys = dbmod.load_keys(os.path.join(ROOT, "logs", "dbkeys.json"))
    k = dbmod.find_key(a.db, keys)
    if not k:
        print("no key for", a.db)
        return 2
    wal = a.db + "-wal" if os.path.exists(a.db + "-wal") else None
    t = time.time()
    img = dbmod.decrypt_db_image(a.db, k, wal)
    plain = os.path.join(os.path.dirname(a.db), os.path.basename(a.db).replace(".db", "") + "_plain.db")
    with open(plain, "wb") as f:
        f.write(img)
    print("decrypted %.1f MB in %.1fs -> %s" % (len(img) / 1e6, time.time() - t, plain))
    c = sqlite3.connect(plain)
    if a.sql:
        for row in c.execute(a.sql):
            print(row)
        return 0
    if a.table:
        cols = [r[1] for r in c.execute("pragma table_info('%s')" % a.table)]
        print("columns:", cols)
        for row in c.execute("select * from '%s' limit %d" % (a.table, a.limit)):
            print(row)
        return 0
    if a.schema:
        for name, sql in c.execute("select name, sql from sqlite_master where type='table' order by name"):
            print(name, "|", (sql or "").replace("\n", " ")[:400])
        return 0
    for (name,) in c.execute("select name from sqlite_master where type='table' order by name"):
        try:
            n = c.execute('select count(*) from "%s"' % name).fetchone()[0]
        except Exception as e:  # noqa: BLE001
            n = "?"
        print("%-40s rows=%s" % (name, n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
