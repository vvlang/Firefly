#!/usr/bin/env python3
"""FireflyMate 安全数据库维护 CLI。

所有维护操作都应该走这里，而不是手写 ``sqlite3.connect(...).execute(...)``。
两条硬约束由 :mod:`backend.db_guard` 提供：

* 默认在**数据库副本**上执行写操作，真库只读；
* 拒绝没有 WHERE 条件的 DELETE / UPDATE，以及 TRUNCATE / DROP TABLE。

示例::

    python3 tools/safe_db.py stats data/fireflymate.db
    python3 tools/safe_db.py query data/fireflymate.db "SELECT COUNT(*) FROM trips"
    python3 tools/safe_db.py exec  data/fireflymate.db "DELETE FROM trips WHERE id = 999"
    python3 tools/safe_db.py backup data/fireflymate.db
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.db_guard import (  # noqa: E402
    DatabaseGuardError,
    backup_database,
    is_production_db,
    open_guarded,
)

TABLES = (
    "trips",
    "trip_points",
    "vehicle_snapshots",
    "parked_sessions",
    "charge_sessions",
    "charge_points",
    "settings",
    "notification_logs",
)


def cmd_stats(args: argparse.Namespace) -> int:
    conn = open_guarded(args.db, allow_production=True, readonly=True)
    try:
        out: dict[str, object] = {"db": str(Path(args.db).resolve()), "production": is_production_db(args.db)}
        rows = {}
        for table in TABLES:
            try:
                n = conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()["c"]
            except sqlite3.Error as exc:
                n = f"ERR: {exc}"
            rows[table] = n
        out["counts"] = rows
        out["sqlite_sequence"] = {
            r["name"]: r["seq"] for r in conn.execute("SELECT name, seq FROM sqlite_sequence")
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        conn.close()
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    conn = open_guarded(args.db, allow_production=True, readonly=True)
    try:
        cur = conn.execute(args.sql)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows = [dict(r) for r in cur.fetchall()]
        if cols:
            print(" | ".join(cols))
            for r in rows:
                print(" | ".join("" if r[c] is None else str(r[c]) for c in cols))
        else:
            print(f"OK, {len(rows)} row(s)")
    finally:
        conn.close()
    return 0


def cmd_backup(args: argparse.Namespace) -> int:
    dest = backup_database(args.db, args.dest_dir)
    print(dest)
    return 0


def cmd_exec(args: argparse.Namespace) -> int:
    """执行写语句。默认在副本上跑；--prod 才会碰真库（需配合 --yes）。"""
    src = Path(args.db).expanduser().resolve(strict=False)
    if not src.exists():
        print(f"找不到数据库: {src}", file=sys.stderr)
        return 2

    if args.prod:
        if not args.yes:
            print(
                "拒绝在生产库上执行：必须同时加 --yes 显式确认。\n"
                "（建议先跑 tools/nas_db.sh 走带自动备份的流程）",
                file=sys.stderr,
            )
            return 3
        backup = backup_database(src)
        print(f"已备份: {backup}", file=sys.stderr)
        conn = open_guarded(src, allow_production=True)
        work_db = src
    else:
        tmpdir = Path(tempfile.mkdtemp(prefix="fireflymate-db-"))
        work_db = tmpdir / src.name
        shutil.copy2(src, work_db)
        print(f"在副本上执行: {work_db}", file=sys.stderr)
        conn = open_guarded(work_db)

    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in [s.strip() for s in args.sql.split(";") if s.strip()]:
                conn.execute(stmt)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        print("已提交", file=sys.stderr)
    except DatabaseGuardError as exc:
        print(f"护栏拦截: {exc}", file=sys.stderr)
        return 4
    finally:
        conn.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="FireflyMate 安全数据库维护 CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    def with_db(sp):
        sp.add_argument("db", help="数据库路径")
        return sp

    with_db(sub.add_parser("stats", help="打印各表行数与自增序列")).set_defaults(func=cmd_stats)
    sp = with_db(sub.add_parser("query", help="执行只读 SELECT"))
    sp.add_argument("sql", help="要执行的 SELECT 语句")
    sp.set_defaults(func=cmd_query)

    sp = with_db(sub.add_parser("backup", help="生成带时间戳的备份副本"))
    sp.add_argument("--dest-dir", default=None, help="备份目录（默认与源库同级）")
    sp.set_defaults(func=cmd_backup)

    sp = with_db(sub.add_parser("exec", help="执行写语句（默认在副本上）"))
    sp.add_argument("sql", help="要执行的 SQL，多条用 ; 分隔")
    sp.add_argument("--prod", action="store_true", help="在生产库上执行（必须同时给 --yes）")
    sp.add_argument("--yes", action="store_true", help="确认在生产库上执行")
    sp.set_defaults(func=cmd_exec)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
