"""官方充电信息导入相关测试。

覆盖：
  - 官方 URL 分类（单笔详情 vs 订单集合），避免 /charge/order/list 被误判；
  - 递归解析：一次粘贴多段抓包 / 整页订单列表能取出全部订单；
  - 幂等性：重复导入不产生重复记录；
  - 融合窗口：同类型可融合，换电单绝不串进充电记录；
  - 车端充电时段：status 抓包可还原最近一次充电时段，并能与官方订单对账；
  - **URL 不被改写**：服务端只原样重放已签名地址，绝不追加分页参数（否则 sign_failed）。
"""

import asyncio
import json
from datetime import datetime

import pytest

from backend.adapters.charge_capture import (
    classify_charge_url,
    order_id_from_detail_url,
    parse_capture,
    parse_charge_payload,
)
from backend.db import get_db, set_setting
from backend.routers import charges as charges_router
from backend.routers.charges import (
    ChargeCaptureImportRequest,
    ChargeOrderSyncRequest,
    ChargeSyncAllRequest,
)

ORDER_A = {
    "order_id": "900000000000000001",
    "type": "charge",
    "consume_power": 28.399,
    "start_time": 1788061182,
    "end_time": 1788064664,
    "charge_duration": 3481,
    "status": "finished",
    "pay_status_desc": "已支付",
    "spot_name": "蔚来超充站 示例中心1号柜",
    "group_name": "示例中心 蔚来超充站",
    "operator_name": "NIO Power",
    "charge_model": "扫码充电",
    "actual_price": 44.55,
    "electricity_price": 33.65,
    "service_price": 10.9,
}

ORDER_B = {
    "order_id": "900000000000000002",
    "type": "charge",
    "consume_power": 11.5,
    "start_time": 1789000000,
    "end_time": 1789003600,
    "charge_duration": 3600,
    "status": "finished",
    "group_name": "某某家充电桩",
    "actual_price": 9.2,
    "electricity_price": 7.8,
    "service_price": 1.4,
}

SWAP_ORDER = {
    "order_id": "900000000000000003",
    "type": "battery_swap",
    "consume_power": 30.0,
    "start_time": 1788061182,
    "end_time": 1788061482,
    "charge_duration": 300,
    "status": "finished",
    "group_name": "蔚来换电站 某某店",
    "actual_price": 39.0,
}


# ---------------------------------------------------------------- URL 分类


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://app.firefly.com.cn/cas/app/api/v1/charge/order/900000000000000001?sign=x", "detail"),
        ("https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=x", "list"),
        ("https://app.firefly.com.cn/cas/app/api/v1/charge/order/history?sign=x", "list"),
        ("https://app.firefly.com.cn/cas/app/api/v1/charge/orders?sign=x", "list"),
        ("https://app.firefly.com.cn/cas/app/api/v1/charge/order?sign=x", "list"),
        ("https://icar.firefly.com.cn/api/2/rvs/vehicle/x/status", None),
    ],
)
def test_classify_charge_url(url, expected):
    assert classify_charge_url(url) == expected


def test_detail_url_order_id():
    url = "https://app.firefly.com.cn/cas/app/api/v1/charge/order/900000000000000001?sign=x"
    assert order_id_from_detail_url(url) == "900000000000000001"


# ---------------------------------------------------------------- 真实抓包解析


def test_parse_real_order_capture(order_capture_text):
    parsed = parse_capture(order_capture_text)
    assert len(parsed.full_orders) == 1
    order = parsed.full_orders[0]
    assert order["order_id"] == "900000000000000001"
    assert order["consume_power"] == 28.399
    assert order["actual_price"] == 44.55
    assert len(parsed.charge_detail_urls) == 1
    # 签名参数必须原样保留
    assert "sign=" in parsed.charge_detail_urls[0]
    assert parsed.authorization.startswith("Bearer ")
    assert parsed.charge_window is None


def test_parse_real_status_capture(status_capture_text):
    parsed = parse_capture(status_capture_text)
    assert parsed.full_orders == []
    window = parsed.charge_window
    assert window is not None
    # 车端上报的最近一次充电：2026-12-23 11:39:00 → 12:33:00
    assert datetime.fromtimestamp(window["start_ts"]).strftime("%Y-%m-%d %H:%M:%S") == "2026-12-23 11:39:00"
    assert datetime.fromtimestamp(window["stop_ts"]).strftime("%Y-%m-%d %H:%M:%S") == "2026-12-23 12:33:00"
    assert window["duration_min"] == 54.0
    # 充电结束后车端会把本次充电电量清零
    assert window["energy_kwh"] == 0.0
    assert window["has_energy"] is False
    assert len(parsed.status_urls) == 1


def test_parse_mixed_bundle(order_capture_text, status_capture_text):
    """多段抓包拼接：既能取出订单，也能取出车端充电时段。"""
    parsed = parse_capture(order_capture_text + "\n====\n" + status_capture_text)
    assert len(parsed.full_orders) == 1
    assert parsed.charge_window is not None
    assert len(parsed.charge_detail_urls) == 1
    assert len(parsed.status_urls) == 1


def test_recursive_extraction_from_list_payload():
    payload = {
        "result_code": "success",
        "data": {
            "list": {
                "total": 3,
                "data": [ORDER_A, ORDER_B, SWAP_ORDER],
            }
        },
    }
    full, refs = parse_charge_payload(payload)
    assert {o["order_id"] for o in full} == {"900000000000000001", "900000000000000002", "900000000000000003"}
    assert refs == []


def test_order_ref_detected_when_fields_missing():
    payload = {"data": {"list": [{"order_id": "900000000000000009", "status": "finished"}]}}
    full, refs = parse_charge_payload(payload)
    assert full == []
    assert len(refs) == 1


# ---------------------------------------------------------------- 接口层


def _run(coro):
    return asyncio.run(coro)


def _sync_token() -> str:
    from backend.db import get_setting

    return str(get_setting("webhook_token", "") or "")

def test_import_capture_batch_is_idempotent():
    text = json.dumps(ORDER_A) + "\n" + json.dumps(ORDER_B)
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=text)))
    assert res["ok"] is True
    assert res["summary"]["created"] == 2
    assert res["summary"]["energy_kwh"] == pytest.approx(39.899, abs=0.01)

    res2 = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=text)))
    assert res2["summary"]["created"] == 0
    assert res2["summary"]["updated"] == 2

    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM charge_sessions").fetchone()["c"] == 2


def test_import_capture_reports_pending_for_partial_orders():
    text = json.dumps({"data": {"list": [{"order_id": "900000000000000009", "status": "finished"}]}})
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=text)))
    assert res["ok"] is False  # 没有可入账的完整订单
    assert res["summary"]["pending"] == 1


def test_sync_order_accepts_whole_list_body():
    body = ChargeOrderSyncRequest(
        order_url="",
        body_text=json.dumps({"data": {"list": {"data": [ORDER_A, ORDER_B, SWAP_ORDER]}}}),
    )
    res = _run(charges_router.sync_charge_order(body, x_sync_token=_sync_token()))
    assert res["ok"] is True
    assert res["summary"]["created"] == 3
    with get_db() as conn:
        types = {
            r["charge_type"]
            for r in conn.execute("SELECT charge_type FROM charge_sessions").fetchall()
        }
    assert types == {"dc_fast", "ac_slow", "swap"}


def test_sync_order_accepts_single_order_body():
    body = ChargeOrderSyncRequest(order_url="", response_body={"data": ORDER_A})
    res = _run(charges_router.sync_charge_order(body, x_sync_token=_sync_token()))
    assert res["ok"] is True
    assert res["summary"]["created"] == 1


def test_sync_order_rejects_wrong_token():
    body = ChargeOrderSyncRequest(order_url="", response_body={"data": ORDER_A})
    with pytest.raises(Exception):
        _run(charges_router.sync_charge_order(body, x_sync_token="wrong-token"))


# ---------------------------------------------------------------- 融合窗口


def test_swap_order_never_merges_into_charge_session():
    """换电单与充电单时间重叠也必须各自成行，不能串类型。"""
    _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=json.dumps(ORDER_A))))
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=json.dumps(SWAP_ORDER))))
    assert res["summary"]["created"] == 1
    assert res["summary"]["merged"] == 0
    with get_db() as conn:
        rows = conn.execute("SELECT charge_type, external_order_id FROM charge_sessions ORDER BY id").fetchall()
    assert [r["charge_type"] for r in rows] == ["dc_fast", "swap"]


def test_same_type_order_merges_into_local_session():
    """本地自动采集的快充记录（同类型、时间重叠）应被官方订单融合补全。"""
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO charge_sessions (
                started_at, ended_at, status, charge_type, energy_added_kwh,
                duration_min, cost_cny, latitude, longitude, location_name
            ) VALUES (?, ?, 'completed', 'dc_fast', 5.0, 60, 5.0, 31.2, 121.4, '本地充电')
            """,
            (datetime.fromtimestamp(1788061182).isoformat(timespec="seconds"),
             datetime.fromtimestamp(1788064664).isoformat(timespec="seconds")),
        )
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=json.dumps(ORDER_A))))
    assert res["summary"]["merged"] == 1
    with get_db() as conn:
        row = conn.execute("SELECT * FROM charge_sessions").fetchone()
    assert row["external_order_id"] == "900000000000000001"
    assert row["energy_added_kwh"] == 28.399
    assert row["cost_cny"] == 44.55
    assert row["electricity_price"] == 33.65
    assert row["service_price"] == 10.9


def test_charge_window_then_official_order_reconciles(status_capture_text):
    """status 抓包先还原充电时段，官方订单后到时融合并补上度数与费用。"""
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=status_capture_text)))
    assert res["ok"] is True
    assert res["summary"]["created"] == 1
    with get_db() as conn:
        stub = conn.execute("SELECT * FROM charge_sessions").fetchone()
    assert stub["started_at"] == "2026-12-23T11:39:00"
    assert stub["ended_at"] == "2026-12-23T12:33:00"
    assert stub["energy_added_kwh"] == 0
    assert stub["external_order_id"] is None
    # 起止 SOC 不可知（抓包时的当前电量不等于该次充电结束时的电量），必须留空而不是填 66%
    assert stub["start_soc"] == 0
    assert stub["end_soc"] is None

    official = {
        "order_id": "900000000000000010",
        "type": "charge",
        "consume_power": 22.4,
        "start_time": 1797997140,
        "end_time": 1798000380,
        "charge_duration": 3240,
        "status": "finished",
        "group_name": "上海某超充站",
        "actual_price": 36.8,
        "electricity_price": 30.0,
        "service_price": 6.8,
    }
    res2 = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=json.dumps(official))))
    assert res2["summary"]["merged"] == 1
    with get_db() as conn:
        row = conn.execute("SELECT * FROM charge_sessions").fetchone()
    assert row["external_order_id"] == "900000000000000010"
    assert row["energy_added_kwh"] == 22.4
    assert row["cost_cny"] == 36.8
    # 官方类型更权威（22.4kWh/54min ≈ 24.9kW → 快充），应覆盖占位记录的推断
    assert row["charge_type"] == "dc_fast"


def test_charge_window_import_is_not_duplicated(status_capture_text):
    _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=status_capture_text)))
    res = _run(charges_router.import_charge_capture(ChargeCaptureImportRequest(raw_text=status_capture_text)))
    assert res["summary"]["skipped"] == 1
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM charge_sessions").fetchone()["c"] == 1


# ---------------------------------------------------------------- URL 不可改写


class _RecordingAdapter:
    """记录被重放的 URL，用来断言服务端没有改写任何参数。"""

    calls: list[tuple[str, str]] = []

    def __init__(self, *args, **kwargs):
        pass

    async def fetch_charge_order(self, url, authorization=None):
        type(self).calls.append(("detail", url))
        return ORDER_A

    async def fetch_charge_order_list(self, url, authorization=None):
        type(self).calls.append(("list", url))
        return {"result_code": "success", "data": {"list": {"data": [ORDER_A, ORDER_B]}}}


def test_sync_all_replays_saved_url_verbatim(monkeypatch):
    saved_list_url = (
        "https://app.firefly.com.cn/cas/app/api/v1/charge/order/list"
        "?language=zh-CN&app_id=102042&timestamp=1798097076&sign=REDACTED_SIGN"
    )
    set_setting("firefly_config", {
        "authorization": "Bearer REDACTED_TEST_TOKEN",
        "charge_list_urls": [saved_list_url],
        "charge_detail_urls": [],
    })
    _RecordingAdapter.calls = []
    monkeypatch.setattr(charges_router, "FireflyAppAdapter", _RecordingAdapter)

    res = _run(charges_router.sync_all_charge_orders(ChargeSyncAllRequest()))
    assert res["ok"] is True
    assert _RecordingAdapter.calls == [("list", saved_list_url)], "URL 必须原样重放，不得追加分页参数"
    assert res["summary"]["created"] == 2
    assert not res["errors"], res["errors"]


def test_sync_all_does_not_paginate(monkeypatch):
    """曾经的实现会拼 page 参数，实测会被官方判为 sign_failed —— 必须已移除。"""
    saved_list_url = "https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=abc"
    set_setting("firefly_config", {
        "authorization": "Bearer REDACTED_TEST_TOKEN",
        "charge_list_urls": [saved_list_url],
    })
    _RecordingAdapter.calls = []
    monkeypatch.setattr(charges_router, "FireflyAppAdapter", _RecordingAdapter)
    _run(charges_router.sync_all_charge_orders(ChargeSyncAllRequest()))
    replayed = [url for _, url in _RecordingAdapter.calls]
    assert all("page=" not in url for url in replayed)


def test_sync_all_with_raw_text_bundle():
    text = json.dumps(ORDER_A) + "\n" + json.dumps(ORDER_B)
    res = _run(charges_router.sync_all_charge_orders(ChargeSyncAllRequest(raw_text=text)))
    assert res["ok"] is True
    assert res["summary"]["created"] == 2


def test_non_official_charge_host_is_rejected(monkeypatch):
    """非官方域名的充电地址必须被拒绝，不能让 NAS 去请求内网地址。"""
    evil_url = "https://192.168.1.10/charge/order/list?sign=abc"
    _RecordingAdapter.calls = []
    monkeypatch.setattr(charges_router, "FireflyAppAdapter", _RecordingAdapter)
    set_setting("firefly_config", {
        "authorization": "Bearer REDACTED_TEST_TOKEN",
        "charge_list_urls": [evil_url],
    })
    res = _run(charges_router.sync_all_charge_orders(ChargeSyncAllRequest()))
    assert res["ok"] is False
    assert _RecordingAdapter.calls == [], "非官方地址不得被回放"
    assert "安全策略拦截" in json.dumps(res["errors"], ensure_ascii=False)


def test_sync_order_with_list_url_replays_whole_page(monkeypatch):
    """Stash 推送列表地址时，应原样重放一次并把这一页订单全部入账。"""
    list_url = "https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=abc"
    _RecordingAdapter.calls = []
    monkeypatch.setattr(charges_router, "FireflyAppAdapter", _RecordingAdapter)
    body = ChargeOrderSyncRequest(order_url=list_url, authorization="Bearer REDACTED_TEST_TOKEN")
    res = _run(charges_router.sync_charge_order(body, x_sync_token=_sync_token()))
    assert res["ok"] is True
    assert res["summary"]["created"] == 2
    assert _RecordingAdapter.calls == [("list", list_url)]


def test_sync_order_records_capture_progress():
    """Stash 每次推送都要记录捕获进度，供前端显示「翻页有没有生效」。"""
    from backend.db import get_setting

    body = ChargeOrderSyncRequest(
        order_url="",
        body_text=json.dumps({"data": {"list": {"data": [ORDER_A, ORDER_B]}}}),
        source="stash_response",
    )
    _run(charges_router.sync_charge_order(body, x_sync_token=_sync_token()))
    progress = get_setting("charge_sync_progress", {}) or {}
    assert progress["captured_orders"] == 2
    assert progress["captured_batches"] == 1
    assert progress["last_source"] == "stash_response"
    assert progress["last_captured_at"]


def test_remember_url_registers_signed_address():
    """Stash 请求脚本只登记「已签名的地址」，不触发重放、不入账。"""
    from backend.db import get_setting

    detail_url = "https://app.firefly.com.cn/cas/app/api/v1/charge/order/900000000000000001?sign=SIG"
    list_url = "https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=1&sign=SIG2"
    res = _run(charges_router.remember_charge_url(
        ChargeOrderSyncRequest(order_url=detail_url), x_sync_token=_sync_token()
    ))
    assert res["ok"] is True
    assert res["kind"] == "detail"
    cfg = get_setting("firefly_config", {}) or {}
    assert detail_url in (cfg.get("charge_detail_urls") or [])

    res2 = _run(charges_router.remember_charge_url(
        ChargeOrderSyncRequest(order_url=list_url), x_sync_token=_sync_token()
    ))
    assert res2["kind"] == "list"
    cfg = get_setting("firefly_config", {}) or {}
    assert list_url in (cfg.get("charge_list_urls") or [])

    # 登记不应产生任何充电记录
    with get_db() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM charge_sessions").fetchone()["c"] == 0


def test_remember_url_rejects_non_official_host():
    with pytest.raises(Exception):
        _run(charges_router.remember_charge_url(
            ChargeOrderSyncRequest(order_url="http://192.168.1.10/charge/order/list"),
            x_sync_token=_sync_token(),
        ))


def test_stash_status_reports_progress():
    body = ChargeOrderSyncRequest(
        order_url="",
        body_text=json.dumps({"data": {"list": {"data": [ORDER_A]}}}),
        source="stash_response",
    )
    _run(charges_router.sync_charge_order(body, x_sync_token=_sync_token()))
    res = charges_router.get_stash_status()
    assert res["ok"] is True
    assert res["captured_orders"] >= 1
    assert "signature_note" in res
