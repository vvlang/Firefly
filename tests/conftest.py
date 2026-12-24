import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 临时数据目录：绝不碰真实的 data/fireflymate.db
_TMP_ROOT = tempfile.mkdtemp(prefix="fireflymate-tests-")
os.environ.setdefault("FIREFLYMATE_DATA_DIR", _TMP_ROOT)
os.environ["FIREFLYMATE_DB_PATH"] = str(pathlib.Path(_TMP_ROOT) / "default.db")
os.environ["FIREFLYMATE_ADAPTER"] = "simulator"
os.environ["FIREFLYMATE_STATIC_DIR"] = str(ROOT / "frontend" / "dist")

import pytest  # noqa: E402

import backend.db as db_module  # noqa: E402
from backend.db import get_db, init_db, set_setting  # noqa: E402
from backend.db_guard import is_production_db  # noqa: E402

FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures"

# 测试用访问令牌（接口鉴权已强制开启）
TEST_ACCESS_TOKEN = "unit-test-access-token-0123456789"


@pytest.fixture(scope="session", autouse=True)
def _never_touch_production_db():
    """任何测试都绝不允许指向生产库。

    2026-12-24 的数据丢失事故就是一条误落在真实库上的 DELETE 造成的，
    这里再加一道硬断言，避免以后有人把 DB_PATH 指回真库。
    """
    for candidate in (os.environ.get("FIREFLYMATE_DB_PATH"), str(db_module.DB_PATH)):
        if candidate and is_production_db(candidate):
            raise RuntimeError(f"拒绝在测试中指向生产库: {candidate}")
    yield


@pytest.fixture(scope="module", autouse=True)
def _isolated_database(request):
    """每个测试模块使用独立的数据库文件。

    安全测试会轮换访问令牌，若与其它模块共用同一个库会互相污染。
    """
    module_dir = pathlib.Path(_TMP_ROOT) / request.module.__name__
    module_dir.mkdir(parents=True, exist_ok=True)
    db_module.DB_PATH = module_dir / "test.db"
    assert not is_production_db(db_module.DB_PATH), "测试库路径不得指向生产库"
    init_db()
    set_setting("webhook_token", TEST_ACCESS_TOKEN)
    yield db_module.DB_PATH


@pytest.fixture(autouse=True)
def _clean_charge_tables():
    """每个用例前清空充电相关表与捕获进度计数，保证互不干扰。"""
    with get_db() as conn:
        conn.execute("DELETE FROM charge_sessions")
        conn.execute("DELETE FROM charge_points")
        conn.execute("DELETE FROM settings WHERE key = 'charge_sync_progress'")
    yield


@pytest.fixture()
def access_token() -> str:
    return TEST_ACCESS_TOKEN


@pytest.fixture()
def status_capture_text() -> str:
    return (FIXTURES / "status_capture_sample.txt").read_text(encoding="utf-8")


@pytest.fixture()
def order_capture_text() -> str:
    return (FIXTURES / "order_capture_sample.txt").read_text(encoding="utf-8")
