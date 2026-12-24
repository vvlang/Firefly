"""安全回归测试：逐条钉住 P0 / P1 / P2 修复。

P0-1  SPA 兜底路由路径穿越 → 可整库下载
P0-2  GET /api/v1/settings 明文回吐 Bearer Token
P0-3  CORS 通配 + 凭据
P1-1  空 token = 免鉴权（失败关闭）
P1-2  只读守卫不校验域名（SSRF）
P2-1  stash 覆写密钥明文外泄
P2-2  无法清空同步密钥
P2-3  演示数据污染真实账本
"""

import os
import pathlib
import socket
import tempfile
import threading
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
import sys  # noqa: E402

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP_DIR = tempfile.mkdtemp(prefix="fireflymate-sec-")
os.environ["FIREFLYMATE_DATA_DIR"] = _TMP_DIR
os.environ["FIREFLYMATE_DB_PATH"] = str(pathlib.Path(_TMP_DIR) / "sec.db")
os.environ["FIREFLYMATE_ADAPTER"] = "simulator"
os.environ["FIREFLYMATE_STATIC_DIR"] = str(ROOT / "frontend" / "dist")

from backend.db import get_db, get_setting, init_db, set_setting  # noqa: E402
from backend.security import (  # noqa: E402
    DEFAULT_TOKEN_PLACEHOLDER,
    ensure_access_token,
    generate_access_token,
    is_allowed_upstream_host,
    is_masked_value,
    mask_authorization,
    redact_settings,
    resolve_within,
    verify_token,
)

TOKEN = "unit-test-access-token-0123456789"


@pytest.fixture(scope="module", autouse=True)
def _db():
    init_db()
    set_setting("webhook_token", TOKEN)
    yield


# ================================================================ P0-1 路径穿越


def test_resolve_within_blocks_traversal(tmp_path):
    base = tmp_path / "dist"
    base.mkdir()
    (base / "index.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "secret.db").write_text("SECRET", encoding="utf-8")

    # 正常文件可解析（resolve_within 只判断是否越界，存在性由调用方判断）
    assert resolve_within(base, "index.html") is not None
    assert resolve_within(base, "assets/app.js") is not None
    assert not resolve_within(base, "assets/app.js").is_file()

    # 各种穿越写法必须被挡下
    for evil in (
        "../secret.db",
        "../../secret.db",
        "..%2f..%2fsecret.db",
        "../../../../etc/passwd",
        "assets/../../secret.db",
    ):
        assert resolve_within(base, evil) is None, f"穿越未被拦截: {evil}"


def test_spa_route_does_not_leak_database():
    """真实起一个实例，用路径穿越请求数据库，必须拿不到数据库内容。"""
    import uvicorn

    from backend.main import app

    port = 18123
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(80):
        if server.started:
            break
        time.sleep(0.15)

    def raw(path: str) -> tuple[str, str]:
        s = socket.create_connection(("127.0.0.1", port), timeout=8)
        s.sendall(
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode()
        )
        buf = b""
        while True:
            d = s.recv(65536)
            if not d:
                break
            buf += d
        s.close()
        text = buf.decode("utf-8", "replace")
        head, _, body = text.partition("\r\n\r\n")
        return head.splitlines()[0] if head else "", body

    try:
        status, body = raw("/..%2f..%2f..%2f..%2f..%2f..%2fetc%2fpasswd")
        assert "root:" not in body, "路径穿越读到了 /etc/passwd"

        status, body = raw("/..%2f..%2fdata%2fsec.db")
        assert "SQLite format 3" not in body, "路径穿越读到了数据库文件"

        # 正常静态资源仍然可用
        status, body = raw("/")
        assert status.startswith("HTTP/1.1 200")
        assert "<!doctype html>" in body.lower()
    finally:
        server.should_exit = True
        time.sleep(0.3)


# ================================================================ P0-2 令牌回吐


def test_settings_endpoint_redacts_sensitive_fields():
    from backend.routers import settings as settings_router

    set_setting("firefly_config", {
        "status_url": "https://icar.firefly.com.cn/api/2/rvs/vehicle/x/status?sign=abc",
        "authorization": "Bearer SUPER_SECRET_TOKEN_VALUE_123456",
        "user_agent": "app_uni/2.11.1",
    })
    set_setting("notify_config", {"bark_url": "https://api.day.app/SECRETKEY", "enabled": True})

    res = settings_router.read_settings()
    body = repr(res)
    assert "SUPER_SECRET_TOKEN_VALUE_123456" not in body, "Bearer Token 被明文返回"
    assert "SECRETKEY" not in body, "推送地址被明文返回"

    cfg = res["settings"]["firefly_config"]
    assert cfg["authorization"].startswith("Bearer ")
    assert "*" in cfg["authorization"]
    # 非敏感字段照常返回
    assert cfg["status_url"].endswith("sign=abc")
    assert res["settings"]["notify_config"]["enabled"] is True


def test_redact_settings_masks_known_keys():
    out = redact_settings({
        "authorization": "Bearer ABCDEFGHIJKLMNOP",
        "webhook_token": "0123456789abcdefghij",
        "nested": {"bark_url": "https://api.day.app/xyz", "keep": "plain"},
        "plain": "value",
    })
    assert out["authorization"] != "Bearer ABCDEFGHIJKLMNOP"
    assert out["webhook_token"] != "0123456789abcdefghij"
    assert out["nested"]["bark_url"] != "https://api.day.app/xyz"
    assert out["nested"]["keep"] == "plain"
    assert out["plain"] == "value"


def test_masked_value_is_recognized():
    real = "Bearer SUPER_SECRET_TOKEN_VALUE_123456"
    masked = mask_authorization(real)
    assert is_masked_value(masked, real, "authorization") is True
    assert is_masked_value("Bearer somethingelse", real, "authorization") is False


def test_adapter_update_keeps_real_token_when_mask_submitted():
    from backend.routers import settings as settings_router
    from backend.models import AdapterConfigUpdate

    real = "Bearer KEEPME_REAL_TOKEN_000000"
    set_setting("firefly_config", {"status_url": "https://icar.firefly.com.cn/x/status", "authorization": real})

    masked = mask_authorization(real)
    settings_router.update_adapter_settings(AdapterConfigUpdate(
        active_adapter="firefly_app",
        firefly_config={"status_url": "https://icar.firefly.com.cn/x/status", "authorization": masked},
    ))
    stored = get_setting("firefly_config", {}) or {}
    assert stored["authorization"] == real, "掩码值不应覆盖真实 Token"


# ================================================================ P0-3 CORS


def test_cors_is_not_wildcard():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    resp = client.get(
        "/api/v1/settings",
        headers={"Origin": "https://evil.example", "X-Access-Token": TOKEN},
    )
    allow_origin = resp.headers.get("access-control-allow-origin")
    assert allow_origin is None or allow_origin != "*", "CORS 仍是通配"
    assert resp.headers.get("access-control-allow-credentials") not in ("true", "True")


def test_preflight_from_evil_origin_is_not_allowed():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    resp = client.options(
        "/api/v1/settings",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    allow_origin = resp.headers.get("access-control-allow-origin")
    assert allow_origin is None or allow_origin != "*"


# ================================================================ P1-1 失败关闭


def test_verify_token_fails_closed():
    set_setting("webhook_token", "")
    assert verify_token("") is False
    assert verify_token("anything") is False

    set_setting("webhook_token", DEFAULT_TOKEN_PLACEHOLDER)
    assert verify_token(DEFAULT_TOKEN_PLACEHOLDER) is False

    set_setting("webhook_token", TOKEN)
    assert verify_token(TOKEN) is True
    assert verify_token("wrong") is False
    assert verify_token(None) is False


def test_ensure_access_token_rotates_legacy_placeholder():
    set_setting("webhook_token", DEFAULT_TOKEN_PLACEHOLDER)
    new_token = ensure_access_token()
    assert new_token != DEFAULT_TOKEN_PLACEHOLDER
    assert len(new_token) >= 32
    assert verify_token(new_token) is True


def test_access_token_file_is_written_with_tight_permissions():
    from backend.security import write_token_file

    token = generate_access_token()
    path = write_token_file(token)
    assert path is not None and path.exists()
    assert path.read_text(encoding="utf-8").strip() == token
    mode = path.stat().st_mode & 0o777
    assert mode == 0o600, f"令牌文件权限应为 0600，实际 {oct(mode)}"


def test_env_var_token_takes_priority():
    os.environ["FIREFLYMATE_ACCESS_TOKEN"] = "env-provided-token-abcdefgh"
    try:
        from backend.security import get_access_token

        assert get_access_token() == "env-provided-token-abcdefgh"
        assert verify_token("env-provided-token-abcdefgh") is True
    finally:
        os.environ.pop("FIREFLYMATE_ACCESS_TOKEN", None)


def test_empty_token_endpoint_rejects():
    """密钥被清空后，推送接口必须 401，而不是放行。"""
    from fastapi.testclient import TestClient

    from backend.main import app

    set_setting("webhook_token", "")
    client = TestClient(app)
    resp = client.post(
        "/api/v1/ingest/telemetry",
        json={"soc": 50, "odometer_km": 100, "est_range_km": 200},
    )
    assert resp.status_code == 401, "空密钥时不得放行"

    resp = client.post(
        "/api/v1/charges/sync-order",
        json={"body_text": "{}"},
        headers={"X-Sync-Token": ""},
    )
    assert resp.status_code == 401, "空密钥时不得放行"

    set_setting("webhook_token", TOKEN)


def test_protected_endpoints_require_token():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    for path in ("/api/v1/settings", "/api/v1/vehicle/status", "/api/v1/trips", "/api/v1/charges"):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} 未鉴权即可访问"
        resp = client.get(path, headers={"X-Access-Token": TOKEN})
        assert resp.status_code == 200, f"{path} 带正确令牌应可访问"


def test_health_is_public():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200


def test_webhook_ingest_accepts_x_webhook_token_header():
    """回归：X-Webhook-Token 是 ingest/telemetry 的正式凭据头，
    不能因为中间件闸门只认 X-Access-Token 而被提前拦成 401。"""
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    payload = {"soc": 50, "odometer_km": 100, "est_range_km": 200}
    resp = client.post("/api/v1/ingest/telemetry", json=payload, headers={"X-Webhook-Token": TOKEN})
    assert resp.status_code == 200, f"X-Webhook-Token 应被接受，实际 {resp.status_code} {resp.text[:120]}"

    # 错误令牌仍必须拒绝
    resp = client.post("/api/v1/ingest/telemetry", json=payload, headers={"X-Webhook-Token": "wrong"})
    assert resp.status_code == 401


def test_stash_push_endpoints_accept_x_sync_token_header():
    """回归：Stash 推送用 X-Sync-Token，中间件必须放行到路由层（而非被提前拦成 401）。"""
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    # sync-order 不会访问上游，用它验证鉴权层放行
    resp = client.post(
        "/api/v1/charges/sync-order",
        json={"body_text": "{}"},
        headers={"X-Sync-Token": TOKEN},
    )
    assert resp.status_code != 401, f"X-Sync-Token 应被放行，实际 {resp.status_code}"

    # 错误令牌必须被拒
    resp = client.post(
        "/api/v1/charges/sync-order",
        json={"body_text": "{}"},
        headers={"X-Sync-Token": "wrong"},
    )
    assert resp.status_code == 401


# ================================================================ P1-2 SSRF


def test_upstream_host_allowlist():
    assert is_allowed_upstream_host("icar.firefly.com.cn") is True
    assert is_allowed_upstream_host("app.firefly.com.cn") is True
    assert is_allowed_upstream_host("gateway-front-external.nio.com") is True
    assert is_allowed_upstream_host("evil.example.com") is False
    assert is_allowed_upstream_host("192.168.1.1") is False
    assert is_allowed_upstream_host("127.0.0.1") is False
    assert is_allowed_upstream_host("") is False
    assert is_allowed_upstream_host(None) is False


def test_readonly_guard_rejects_non_official_hosts():
    from backend.adapters.firefly_app import _assert_readonly_firefly_url

    _assert_readonly_firefly_url(
        "https://icar.firefly.com.cn/api/2/rvs/vehicle/x/status?sign=1", ("/status",)
    )
    for evil in (
        "https://evil.example.com/latest/meta/status",
        "http://192.168.1.1/admin/status",
        "http://127.0.0.1:8090/api/v1/settings",
        "https://icar.firefly.com.cn.evil.com/status",
    ):
        with pytest.raises(ValueError) as exc:
            _assert_readonly_firefly_url(evil, ("/status",))
        assert "白名单" in str(exc.value) or "安全策略" in str(exc.value)


def test_http_generic_adapter_rejects_internal_host():
    import asyncio

    from backend.adapters.http_generic import GenericHTTPAdapter

    adapter = GenericHTTPAdapter(override_config={"url": "http://192.168.1.50/api/state"})
    with pytest.raises(ValueError) as exc:
        asyncio.run(adapter.fetch())
    assert "白名单" in str(exc.value)


# ================================================================ P2


def test_stash_override_requires_token_and_is_not_cached():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    # 未鉴权不得取到覆写文件
    resp = client.get("/api/v1/settings/stash.stoverride")
    assert resp.status_code == 401

    resp = client.get("/api/v1/settings/stash.stoverride", headers={"X-Access-Token": TOKEN})
    assert resp.status_code == 200
    assert "Cache-Control" in resp.headers
    assert "no-store" in resp.headers.get("Cache-Control", "")


def test_stash_override_does_not_use_legacy_placeholder():
    from fastapi.testclient import TestClient

    from backend.main import app

    set_setting("webhook_token", DEFAULT_TOKEN_PLACEHOLDER)
    client = TestClient(app)
    resp = client.get("/api/v1/settings/stash.stoverride", headers={"X-Access-Token": DEFAULT_TOKEN_PLACEHOLDER})
    assert resp.status_code == 401, "占位弱口令不得放行"
    set_setting("webhook_token", TOKEN)


def test_webhook_token_cannot_be_cleared_to_empty():
    """访问令牌与同步密钥共用 webhook_token，置空会让所有接口 401 ⇒ 必须拒绝。"""
    from fastapi import HTTPException

    from backend.models import AdapterConfigUpdate
    from backend.routers import settings as settings_router

    set_setting("webhook_token", "some-long-token-value-12345")
    with pytest.raises(HTTPException) as exc:
        settings_router.update_adapter_settings(
            AdapterConfigUpdate(active_adapter="simulator", webhook_token="")
        )
    assert exc.value.status_code == 400
    assert get_setting("webhook_token") == "some-long-token-value-12345", "空值不应清空访问令牌"
    set_setting("webhook_token", TOKEN)


def test_adapter_update_keeps_access_token_when_mask_submitted():
    """前端把 GET /settings 的脱敏 webhook_token 原样回传时，不得覆盖真实令牌。

    掩码长度恰好 16（12 个星号 + 末尾 4 位），刚好绕过最小长度校验，
    所以必须靠「等于掩码」识别而不是靠长度。
    """
    from backend.models import AdapterConfigUpdate
    from backend.routers import settings as settings_router

    settings_router.update_adapter_settings(
        AdapterConfigUpdate(active_adapter="simulator", webhook_token=TOKEN)
    )
    masked = redact_settings({"webhook_token": TOKEN})["webhook_token"]
    assert len(masked) == 16 and masked != TOKEN

    # 模拟只改昵称、令牌字段原样回传掩码
    settings_router.update_adapter_settings(
        AdapterConfigUpdate(active_adapter="simulator", vehicle_name="改个昵称", webhook_token=masked)
    )
    assert get_setting("webhook_token") == TOKEN, "掩码不得覆盖真实访问令牌"
    assert verify_token(TOKEN) is True
    assert verify_token(masked) is False


def test_adapter_update_accepts_new_strong_token():
    from backend.models import AdapterConfigUpdate
    from backend.routers import settings as settings_router

    new_token = "brand-new-access-token-0123456789"
    settings_router.update_adapter_settings(
        AdapterConfigUpdate(active_adapter="simulator", webhook_token=new_token)
    )
    assert get_setting("webhook_token") == new_token
    assert verify_token(new_token) is True
    set_setting("webhook_token", TOKEN)


def test_notify_update_keeps_masked_secrets():
    """通知配置的推送地址在 GET 时是掩码；整表回传不得把真实地址覆盖成掩码。"""
    from backend.models import NotifyConfigUpdate
    from backend.routers import settings as settings_router

    real = {
        "enabled": True,
        "bark_url": "https://api.day.app/REALKEY123456/",
        "wecom_webhook": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=REALKEY",
        "serverchan_key": "SCT1234567890abcdef",
        "custom_webhook_url": "",
    }
    set_setting("notify_config", real)

    redacted = redact_settings(real)
    settings_router.update_notify_settings(NotifyConfigUpdate.model_validate(redacted))

    stored = get_setting("notify_config", {}) or {}
    assert stored["bark_url"] == real["bark_url"]
    assert stored["wecom_webhook"] == real["wecom_webhook"]
    assert stored["serverchan_key"] == real["serverchan_key"]

    # 明确改动仍然生效，清空也允许（清空是主动意图，不是掩码）
    settings_router.update_notify_settings(
        NotifyConfigUpdate.model_validate({**redacted, "bark_url": "https://api.day.app/NEWKEY/"})
    )
    assert get_setting("notify_config", {})["bark_url"] == "https://api.day.app/NEWKEY/"
    settings_router.update_notify_settings(
        NotifyConfigUpdate.model_validate({**redacted, "serverchan_key": ""})
    )
    assert get_setting("notify_config", {})["serverchan_key"] == ""


def test_http_config_masked_header_is_preserved():
    from backend.models import AdapterConfigUpdate
    from backend.routers import settings as settings_router

    set_setting("http_config", {
        "url": "https://icar.firefly.com.cn/api/status",
        "headers": {"Authorization": "Bearer REAL_TOKEN_VALUE_123456", "X-Trace": "keep"},
    })
    settings_router.update_adapter_settings(AdapterConfigUpdate(
        active_adapter="simulator",
        http_config={
            "url": "https://icar.firefly.com.cn/api/status",
            "headers": {"Authorization": "Bearer ************3456", "X-Trace": "keep"},
        },
    ))
    headers = (get_setting("http_config", {}) or {}).get("headers", {})
    assert headers["Authorization"] == "Bearer REAL_TOKEN_VALUE_123456"
    assert headers["X-Trace"] == "keep"


def test_webhook_token_rejects_weak_value():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    resp = client.put(
        "/api/v1/settings/adapter",
        json={"active_adapter": "simulator", "webhook_token": "short"},
        headers={"X-Access-Token": TOKEN},
    )
    assert resp.status_code == 400
    assert get_setting("webhook_token") == TOKEN


def test_rotate_access_token_invalidates_old():
    from fastapi.testclient import TestClient

    from backend.main import app

    client = TestClient(app)
    resp = client.post("/api/v1/settings/access-token/rotate", headers={"X-Access-Token": TOKEN})
    assert resp.status_code == 200
    new_token = resp.json()["token"]
    assert new_token != TOKEN
    assert verify_token(new_token) is True
    assert verify_token(TOKEN) is False
    # 旧令牌立即失效
    assert client.get("/api/v1/settings", headers={"X-Access-Token": TOKEN}).status_code == 401
    set_setting("webhook_token", TOKEN)


def test_seed_demo_data_does_not_pollute_real_ledger():
    """P2-3：真车已有充电记录时，不应插入演示数据。"""
    from backend.adapters.simulator import seed_demo_data_if_empty

    with get_db() as conn:
        conn.execute("DELETE FROM trips")
        conn.execute("DELETE FROM trip_points")
        conn.execute("DELETE FROM charge_sessions")
        conn.execute("DELETE FROM charge_points")
        conn.execute("DELETE FROM parked_sessions")
        conn.execute("DELETE FROM vehicle_snapshots")
        # 只有充电记录，没有任何行程
        conn.execute(
            """
            INSERT INTO charge_sessions (
                started_at, ended_at, status, charge_type, energy_added_kwh,
                duration_min, cost_cny, latitude, longitude, location_name
            ) VALUES ('2026-12-23T11:39:00', '2026-12-23T12:33:00', 'completed',
                      'dc_fast', 20.0, 54, 30.0, 31.2, 121.4, '真实充电点')
            """
        )

    seed_demo_data_if_empty()

    with get_db() as conn:
        trip_count = conn.execute("SELECT COUNT(*) c FROM trips").fetchone()["c"]
        charge_rows = conn.execute("SELECT location_name FROM charge_sessions").fetchall()
    assert trip_count == 0, "演示行程污染了真实数据"
    assert len(charge_rows) == 1
    assert charge_rows[0]["location_name"] == "真实充电点"


def test_seed_demo_data_still_works_on_empty_db():
    from backend.adapters.simulator import seed_demo_data_if_empty

    with get_db() as conn:
        conn.execute("DELETE FROM trips")
        conn.execute("DELETE FROM trip_points")
        conn.execute("DELETE FROM charge_sessions")
        conn.execute("DELETE FROM charge_points")
        conn.execute("DELETE FROM parked_sessions")
        conn.execute("DELETE FROM vehicle_snapshots")

    seed_demo_data_if_empty()
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM trips").fetchone()["c"] > 0
