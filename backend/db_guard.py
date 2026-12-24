"""数据库操作护栏。

事故背景
--------
2026-12-24 在 NAS 上跑清理脚本时写了::

    cur.execute("DELETE FROM trips")        # 没有 WHERE
    cur.execute("DELETE FROM trip_points")  # 没有 WHERE

脚本本意是清理功率算法的回放测试数据，却直接作用在真实库上，
一次性抹掉了 306 条真实行程、87910 条轨迹点与 290 条真实快照。

本模块把这条教训固化成两道硬约束，供所有维护脚本使用：

1. **目标护栏** —— 默认拒绝在生产库（NAS ``/vol1/1000/soft/firfly/data/fireflymate.db``，
   容器内 ``/app/data/fireflymate.db``）上做写操作。要动真库必须显式传
   ``allow_production=True``，并且先调 :func:`backup_database` 留档。
2. **语句护栏** —— 拒绝没有 WHERE 条件的 ``DELETE`` / ``UPDATE``，以及 ``TRUNCATE`` /
   ``DROP TABLE`` 这类无 WHERE 可写的破坏性语句。

用法::

    from backend.db_guard import backup_database, open_guarded

    backup_database(db_path)                      # 先留档
    with open_guarded(db_path, allow_production=True) as conn:
        conn.execute("DELETE FROM vehicle_snapshots WHERE id = ?", (769,))
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

__all__ = [
    "DatabaseGuardError",
    "ProductionDatabaseError",
    "UnguardedStatementError",
    "PRODUCTION_DB_PATHS",
    "is_production_db",
    "assert_safe_target",
    "assert_guarded_sql",
    "open_guarded",
    "backup_database",
]

# 已知的生产库路径：NAS 宿主路径 + 容器内挂载路径
PRODUCTION_DB_PATHS = (
    "/vol1/1000/soft/firfly/data/fireflymate.db",
    "/app/data/fireflymate.db",
)

# 破坏性语句（无 WHERE 可写）
_UNBOUNDED_PREFIXES = (
    r"DELETE\s+FROM",
    r"UPDATE",
    r"TRUNCATE\b",
    r"DROP\s+TABLE",
    r"DROP\s+INDEX",
)

_COMMENT_RE = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_STRING_RE = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")


class DatabaseGuardError(RuntimeError):
    """护栏拦截时的基类异常。"""


class ProductionDatabaseError(DatabaseGuardError):
    """试图在生产库上做危险操作。"""


class UnguardedStatementError(DatabaseGuardError):
    """语句缺少 WHERE 等必要约束。"""


def _normalize(path: os.PathLike | str) -> str:
    return str(Path(path).expanduser().resolve(strict=False))


def is_production_db(path: os.PathLike | str) -> bool:
    """判断目标路径是否指向生产库。"""
    try:
        target = _normalize(path)
    except (OSError, ValueError):
        return False
    for prod in PRODUCTION_DB_PATHS:
        if target == _normalize(prod):
            return True
    # 宿主机与容器路径互为映射
    if target.startswith("/vol1/1000/soft/firfly/"):
        return True
    if target.startswith("/app/data/") and target.endswith(".db"):
        return True
    return False


def assert_safe_target(path: os.PathLike | str, *, allow_production: bool = False) -> Path:
    """校验目标库路径；生产库必须显式放行。

    Returns:
        解析后的绝对路径。
    """
    target = Path(path).expanduser().resolve(strict=False)
    if is_production_db(target) and not allow_production:
        raise ProductionDatabaseError(
            f"拒绝在生产库 {target} 上执行写操作。\n"
            "确需修改真库时：先 backup_database() 留档，再显式传 allow_production=True。\n"
            "日常验证请复制一份副本再操作。"
        )
    return target


def _strip_noise(sql: str) -> str:
    """去掉注释与字符串字面量，避免 'WHERE' 出现在字符串里骗过检查。"""
    without_comments = _COMMENT_RE.sub(" ", sql)
    return _STRING_RE.sub("''", without_comments)


def assert_guarded_sql(sql: str, *, allow_unbounded: bool = False) -> str:
    """校验单条语句是否满足护栏要求。

    Args:
        sql: 待执行语句。
        allow_unbounded: 允许无 WHERE 的破坏性语句（仅供确实需要清空表的场景）。

    Returns:
        原样返回，便于链式调用。
    """
    if not isinstance(sql, str):
        raise UnguardedStatementError(f"SQL 必须是字符串，收到 {type(sql)!r}")
    stripped = _strip_noise(sql).strip()
    if not stripped:
        return sql
    upper = stripped.upper()
    if not any(re.match(p, upper) for p in _UNBOUNDED_PREFIXES):
        return sql
    if allow_unbounded:
        return sql
    if re.search(r"\bWHERE\b", upper):
        return sql
    kind = stripped.split(None, 2)[0].upper()
    raise UnguardedStatementError(
        f"拒绝执行无 WHERE 条件的破坏性语句（{kind}）：{stripped[:160]!r}\n"
        "这类语句在真实库上曾造成整表数据丢失。请补上 WHERE，"
        "或确需清空整表时显式传 allow_unbounded=True。"
    )


class _GuardedConnection(sqlite3.Connection):
    """所有 execute 都先过一遍语句护栏。"""

    def execute(self, sql, parameters=(), /, *args):  # type: ignore[override]
        assert_guarded_sql(sql)
        return super().execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters, /, *args):  # type: ignore[override]
        assert_guarded_sql(sql)
        return super().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script, /, *args):  # type: ignore[override]
        for stmt in sql_script.split(";"):
            if stmt.strip():
                assert_guarded_sql(stmt)
        return super().executescript(sql_script)


def open_guarded(
    path: os.PathLike | str,
    *,
    allow_production: bool = False,
    readonly: bool = False,
) -> sqlite3.Connection:
    """打开带护栏的数据库连接。

    Args:
        path: 数据库路径。
        allow_production: 是否允许指向生产库。
        readonly: 只读模式（以 ``file:...?mode=ro`` 打开，不产生写锁）。
    """
    target = assert_safe_target(path, allow_production=allow_production)
    if readonly:
        uri = f"file:{target}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, factory=_GuardedConnection, timeout=30.0)
    else:
        conn = sqlite3.connect(str(target), factory=_GuardedConnection, timeout=30.0)
    conn.row_factory = sqlite3.Row
    return conn


def backup_database(
    path: os.PathLike | str,
    dest_dir: Optional[os.PathLike | str] = None,
    *,
    prefix: str = "backup",
) -> Path:
    """给数据库做一份带时间戳的备份副本，返回备份文件路径。

    生产库在写入前应先调用它留档。
    """
    src = Path(path).expanduser().resolve(strict=False)
    if not src.exists():
        raise FileNotFoundError(f"数据库不存在: {src}")
    base = Path(dest_dir) if dest_dir else src.parent
    base.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest_dir_path = base / f"{prefix}-{stamp}"
    dest_dir_path.mkdir(parents=True, exist_ok=True)
    dest = dest_dir_path / src.name
    shutil.copy2(src, dest)
    return dest
