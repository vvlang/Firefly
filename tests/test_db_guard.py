"""数据库护栏测试。

这些用例锁死 2026-12-24 事故教训的两条硬约束：
生产库必须显式放行、无 WHERE 的破坏性语句必须被拒。
"""

import sqlite3

import pytest

from backend.db_guard import (
    ProductionDatabaseError,
    UnguardedStatementError,
    assert_guarded_sql,
    assert_safe_target,
    backup_database,
    is_production_db,
    open_guarded,
)

PROD_PATH = "/vol1/1000/soft/firfly/data/fireflymate.db"


# --------------------------------------------------------------------------
# 目标护栏
# --------------------------------------------------------------------------
def test_production_path_is_recognized():
    assert is_production_db(PROD_PATH) is True
    assert is_production_db("/app/data/fireflymate.db") is True


def test_local_paths_are_not_production(tmp_path):
    assert is_production_db(tmp_path / "test.db") is False
    assert is_production_db("/tmp/whatever.db") is False


def test_safe_target_rejects_production_by_default():
    with pytest.raises(ProductionDatabaseError) as exc:
        assert_safe_target(PROD_PATH)
    assert "生产库" in str(exc.value)


def test_safe_target_allows_production_when_explicit():
    assert assert_safe_target(PROD_PATH, allow_production=True) is not None


def test_safe_target_accepts_normal_path(tmp_path):
    p = tmp_path / "db.sqlite"
    assert assert_safe_target(p) == p.resolve()


# --------------------------------------------------------------------------
# 语句护栏
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM trips",
        "delete from trips",
        "  DELETE   FROM   trips  ",
        "DELETE FROM trip_points;",
        "UPDATE trips SET distance_km = 0",
        "TRUNCATE trips",
        "DROP TABLE trips",
        "DROP INDEX idx_charges_external_order",
    ],
)
def test_unbounded_destructive_statements_are_blocked(sql):
    with pytest.raises(UnguardedStatementError):
        assert_guarded_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM vehicle_snapshots WHERE id = 769",
        "UPDATE trips SET distance_km = 0 WHERE id = 302",
        "update trips set distance_km=0 where id=1",
        "SELECT COUNT(*) FROM trips",
        "INSERT INTO settings (key, value) VALUES ('a', 'b')",
        "CREATE INDEX idx_x ON trips (id)",
        "DELETE FROM trips WHERE external_trip_id = '1798103229'",
    ],
)
def test_safe_statements_pass(sql):
    assert assert_guarded_sql(sql) == sql


def test_where_inside_string_literal_does_not_count():
    """'DELETE FROM x WHERE y' 这种字符串里的 WHERE 不算有约束。"""
    sql = "DELETE FROM trips WHERE notes = 'no WHERE clause here'"
    # 有真正的 WHERE 关键字，语句本身合法 -> 放行
    assert assert_guarded_sql(sql) == sql

    sql2 = "DELETE FROM trips /* WHERE id = 1 */"
    with pytest.raises(UnguardedStatementError):
        assert_guarded_sql(sql2)


def test_comment_cannot_spoof_where():
    sql = "UPDATE trips SET x = 1 -- WHERE id = 1\n"
    with pytest.raises(UnguardedStatementError):
        assert_guarded_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE trips SET notes = ''\nWHERE id = 1",
        "DELETE FROM trip_points\nWHERE trip_id = 302",
        "UPDATE trips SET notes = '' WHERE\n  id = 1",
        "DELETE FROM trips\tWHERE id = 1",
    ],
)
def test_multiline_statement_with_where_is_allowed(sql):
    """WHERE 前是换行/制表符时也应识别为有约束，不能被误拦。"""
    assert assert_guarded_sql(sql) == sql


def test_allow_unbounded_opt_in():
    assert assert_guarded_sql("DELETE FROM trips", allow_unbounded=True) == "DELETE FROM trips"


# --------------------------------------------------------------------------
# 连接层护栏
# --------------------------------------------------------------------------
def test_guarded_connection_blocks_unbounded_delete(tmp_path):
    db = tmp_path / "t.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE trips (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO trips (id, name) VALUES (1, 'a')")
    conn.commit()
    conn.close()

    guarded = open_guarded(db)
    with pytest.raises(UnguardedStatementError):
        guarded.execute("DELETE FROM trips")
    # 带 WHERE 的正常操作照常执行
    guarded.execute("DELETE FROM trips WHERE id = 1")
    guarded.commit()
    assert guarded.execute("SELECT COUNT(*) FROM trips").fetchone()[0] == 0
    guarded.close()


def test_guarded_connection_allows_select(tmp_path):
    db = tmp_path / "t.db"
    sqlite3.connect(db).close()
    guarded = open_guarded(db)
    assert guarded.execute("SELECT name FROM sqlite_master").fetchall() == []
    guarded.close()


# --------------------------------------------------------------------------
# 备份
# --------------------------------------------------------------------------
def test_backup_database_creates_timestamped_copy(tmp_path):
    db = tmp_path / "fireflymate.db"
    sqlite3.connect(db).close()
    dest = backup_database(db)
    assert dest.exists()
    assert dest.parent.name.startswith("backup-")
    assert dest.name == "fireflymate.db"
