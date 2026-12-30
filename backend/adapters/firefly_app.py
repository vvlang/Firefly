from datetime import datetime
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from backend.adapters.base import BaseAdapter
from backend.db import get_setting
from backend.models import TirePressure, TireTemp, VehicleState, VehicleTelemetry
from backend.security import allowed_upstream_hosts, is_allowed_upstream_host


class FireflyTokenExpiredError(RuntimeError):
    """Firefly 账号 Token 过期或鉴权被拒"""


# 严格只读安全守卫：禁止任何可能涉及控车、唤醒、写入的路径关键词
_FORBIDDEN_PATH_KEYWORDS = (
    "ctrl", "control", "cmd", "command", "set_", "exe_",
    "unlock", "lock", "wakeup", "wake_up", "climate", "honk",
    "flash", "window", "door", "trunk", "tailgate", "charge/start",
    "charge/stop", "remote_operate", "immobilizer",
)


def _assert_readonly_firefly_url(url: str, allowed_path_markers: tuple[str, ...]) -> None:
    """严格只读守卫：主机白名单 + 路径关键词拦截 + 路径白名单。

    P1 修复（SSRF）：原先只检查路径，不校验主机，
    导致 https://evil.example.com/latest/meta/status 这类任意地址都能通过，
    NAS 会被当成跳板去请求内网服务，并把 Authorization 头发过去。
    现在必须命中官方域名白名单才放行。
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("仅允许 HTTP(S) 只读查询地址")
    host = (parsed.hostname or "").lower()
    if not is_allowed_upstream_host(host):
        raise ValueError(
            f"安全策略拦截：主机 '{host}' 不在官方只读接口白名单内"
            f"（允许：{', '.join(sorted(allowed_upstream_hosts()))}）"
        )
    path_lower = parsed.path.lower()
    for bad in _FORBIDDEN_PATH_KEYWORDS:
        if bad in path_lower:
            raise ValueError(f"安全策略拦截：检测到疑似控车/写入路径关键词 '{bad}'，FireflyMate 仅允许只读查询")
    if not any(m in path_lower for m in allowed_path_markers):
        raise ValueError(f"安全策略拦截：URL 路径不在只读白名单 {allowed_path_markers} 内")


def _parse_tire_pressure(tyre_s: dict[str, Any], *keys: str) -> Optional[float]:
    """安全解析单轮胎压（bar）。

    - 兼容 bar (0.5 ~ 5.0) 与 kPa (50 ~ 500，自动 ÷100 换算为 bar)；
    - 过滤 TPMS 休眠/未就绪时的哨兵值（0、-1、255、65535、空串等）。
    """
    for k in keys:
        raw = tyre_s.get(k)
        if raw is None or raw == "":
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if 50.0 <= v <= 500.0:
            v = v / 100.0
        if 0.5 <= v <= 5.0:
            return round(v, 2)
    return None


def _parse_tire_temp(tyre_s: dict[str, Any], *keys: str) -> Optional[float]:
    """安全解析单轮胎温（°C）。

    过滤 CAN/TPMS 常见未就绪哨兵值（如 -40°C、-50°C、215°C、255°C、空串等）。
    """
    for k in keys:
        raw = tyre_s.get(k)
        if raw is None or raw == "":
            continue
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if -35.0 <= v <= 120.0:
            return round(v, 1)
    return None


def build_journey_url_from_status(status_url: str, status_payload: dict[str, Any]) -> str:
    """根据 status_url 与 status 响应中自带的 vehicle_id / account_id 自动推导无 sign 行程网关 URL"""
    data = status_payload.get("data") or {}
    vehicle_id = str(data.get("vehicle_id") or "").strip()
    parsed = urlparse(status_url)
    qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

    if not vehicle_id:
        parts = parsed.path.split("/")
        if "vehicle" in parts:
            idx = parts.index("vehicle")
            if idx + 1 < len(parts):
                vehicle_id = parts[idx + 1]

    offcar = data.get("offcar_mode_status") or {}
    account_id = (
        offcar.get("defender_account_id")
        or offcar.get("camping_account_id")
        or offcar.get("remote_video_acc_id")
        or ""
    )
    if not vehicle_id or not account_id:
        return ""

    params = {
        "vehicle_id": vehicle_id,
        "account_id": str(account_id),
        "origin_app_id": qs.get("app_id", "102042"),
        "token_app_id": qs.get("app_id", "102042"),
        "language": "zh-Hans",
        "lang": "zh-Hans",
        "hash_type": "sha256",
        "app_ver": qs.get("app_ver", "2.11.1"),
    }
    return f"https://gateway-front-external.nio.com/firefly/moat/2000443/api/1/vehicle/journey_merge/status?{urlencode(params)}"


class FireflyAppAdapter(BaseAdapter):
    """
    蔚来萤火虫 (firefly) 原生 App 私有接口适配器：
    - 实时状态：GET https://icar.firefly.com.cn/api/2/rvs/vehicle/{vehicle_id}/status?...&sign=...
    - 最新行程（无 sign 网关）：GET https://gateway-front-external.nio.com/firefly/moat/2000443/api/1/vehicle/journey_merge/status?...
    """

    name = "firefly_app"

    def __init__(self, override_config: Optional[dict[str, Any]] = None) -> None:
        self._override_config = override_config

    def _cfg(self) -> dict[str, Any]:
        if self._override_config is not None:
            return self._override_config
        return get_setting("firefly_config", {}) or {}

    def _headers(self, for_gateway: bool = False) -> dict[str, str]:
        cfg = self._cfg()
        auth = (cfg.get("authorization") or "").strip()
        if auth and not auth.lower().startswith("bearer "):
            auth = f"Bearer {auth}"
        ua = (cfg.get("user_agent") or "").strip() or (
            "app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1"
        )
        headers = {
            "Accept": "application/json,text/json,text/plain",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
            "Authorization": auth,
            "User-Agent": ua,
        }
        if for_gateway:
            headers["X-Request-Brand"] = "fy"
        return headers

    async def fetch_raw_status(self) -> dict[str, Any]:
        cfg = self._cfg()
        url = (cfg.get("status_url") or "").strip()
        if not url:
            raise ValueError("尚未配置萤火虫实时状态接口 URL（请在系统设置中填入抓包获得的 status URL 和 Bearer Token）")
        _assert_readonly_firefly_url(url, ("/status",))

        timeout = float(cfg.get("timeout_sec", 12))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=self._headers(for_gateway=False))
            if resp.status_code in (401, 403):
                raise FireflyTokenExpiredError(f"Firefly API 鉴权失败 (HTTP {resp.status_code})，请重新抓包更新 Bearer Token")
            resp.raise_for_status()
            payload = resp.json()

        if payload.get("result_code") != "success":
            msg = payload.get("message") or payload.get("result_code") or "未知错误"
            if "token" in str(msg).lower() or "auth" in str(msg).lower():
                raise FireflyTokenExpiredError(f"Firefly Token 失效: {msg}")
            raise RuntimeError(f"Firefly 状态接口返回异常: {msg}")
        return payload

    async def fetch(self) -> VehicleTelemetry:
        payload = await self.fetch_raw_status()
        return self.parse_status_payload(payload)

    @staticmethod
    def parse_status_payload(payload: dict[str, Any]) -> VehicleTelemetry:
        data = payload.get("data") or {}
        soc_s = data.get("soc_status") or {}
        ext_s = data.get("exterior_status") or {}
        pos_s = data.get("position_status") or {}
        hvac_s = data.get("hvac_status") or {}
        tyre_s = data.get("tyre_status") or {}
        door_s = data.get("door_status") or {}
        win_s = data.get("window_status") or {}
        conn_s = data.get("connection_status") or {}
        offcar_s = data.get("offcar_mode_status") or {}
        fota_s = data.get("fota_status") or {}
        swap_s = data.get("power_swap_order") or {}

        # 状态推断：换电 -> 充电 -> 行驶 -> 驻车/离线
        # 注意：蔚来/萤火虫 RVS 接口返回的 soc_status.charging_power 单位是瓦特 (W)，
        # 例如 59500.0 W = 59.5 kW（与 charging_voltage * charging_current 一致），必须 ÷1000 换算为 kW
        charge_state = int(soc_s.get("charge_state") or 0)
        raw_charging_power_w = float(soc_s.get("charging_power") or 0.0)
        charging_power = round(raw_charging_power_w / 1000.0, 2) if raw_charging_power_w else 0.0
        pwr_swap_sts = int(soc_s.get("pwr_swap_mod_sts") or 0)
        swap_order_show = bool(swap_s.get("show", False))
        vehicle_state_code = int(ext_s.get("vehicle_state") if ext_s.get("vehicle_state") is not None else 2)
        connected = bool(conn_s.get("connected", True))

        is_charging = charge_state in (1, 2) or charging_power > 0.3
        is_plugged_in = bool(soc_s.get("chrgr_plugin_sts") or 0) or is_charging

        state: VehicleState
        if pwr_swap_sts > 0 or swap_order_show:
            state = "swapping"
        elif is_charging:
            state = "charging"
        elif vehicle_state_code in (0, 1):
            # 蔚来 RVS 协议中 vehicle_state: 0/1 通常为行驶或上电 READY，2 为驻车/休眠
            state = "driving"
        elif not connected:
            state = "offline"
        else:
            state = "parked"

        # 充电类型：charger_type 或功率判断
        charge_type = None
        if is_charging:
            charge_type = "dc_fast" if abs(charging_power) >= 15.0 else "ac_slow"

        # 门窗锁：蔚来 RVS 中 door_ajar_*_status == 1 为关闭，0 为打开；vehicle_lock_status == 1 为已锁
        doors_open = any(
            door_s.get(k) == 0
            for k in (
                "door_ajar_front_left_status",
                "door_ajar_front_right_status",
                "door_ajar_rear_left_status",
                "door_ajar_rear_right_status",
            )
        )
        trunk_open = door_s.get("tailgate_ajar_status") == 0 or door_s.get("engine_hood_ajar_status") == 0
        locked = door_s.get("vehicle_lock_status", 1) == 1
        windows_open = any(
            float(win_s.get(k) or 0) > 0
            for k in (
                "win_front_left_posn",
                "win_front_right_posn",
                "win_rear_left_posn",
                "win_rear_right_posn",
                "sun_roof_posn",
            )
        )

        sample_time_ms = (
            pos_s.get("sample_time")
            or soc_s.get("sample_time")
            or ext_s.get("sample_time")
        )
        raw_speed = pos_s.get("speed") or ext_s.get("speed") or 0.0
        raw_heading = pos_s.get("heading") or pos_s.get("direction") or 0.0

        return VehicleTelemetry(
            timestamp=datetime.now(),
            sample_time_ms=int(sample_time_ms) if sample_time_ms else None,
            state=state,
            connected=connected,
            soc=float(soc_s.get("soc") or 0.0),
            est_range_km=float(soc_s.get("remaining_range") or 0.0),
            actual_range_km=(
                float(soc_s["remaining_actual_range"])
                if soc_s.get("remaining_actual_range") is not None
                else None
            ),
            odometer_km=float(ext_s.get("mileage") or 0.0),
            latitude=float(pos_s.get("latitude") or 31.2304),
            longitude=float(pos_s.get("longitude") or 121.4737),
            coord_type="gcj02",
            speed_kmh=float(raw_speed),
            heading=float(raw_heading),
            power_kw=charging_power,
            voltage_v=float(soc_s["charging_voltage"]) if soc_s.get("charging_voltage") is not None else None,
            current_a=float(soc_s["charging_current"]) if soc_s.get("charging_current") is not None else None,
            charging_energy_kwh=float(soc_s["chrg_eny"]) if soc_s.get("chrg_eny") is not None else None,
            # 车端本次充电累计电量：充电过程中有效，结束后车端会清零
            session_charge_kwh=float(soc_s["chrg_eny"]) if soc_s.get("chrg_eny") is not None else None,
            inside_temp_c=float(hvac_s["temperature"]) if hvac_s.get("temperature") is not None else None,
            outside_temp_c=float(hvac_s["outside_temperature"]) if hvac_s.get("outside_temperature") is not None else None,
            is_charging=is_charging,
            is_plugged_in=is_plugged_in,
            charge_type=charge_type,
            charge_limit_soc=int(soc_s.get("charging_limit") or 100),
            locked=locked,
            doors_open=doors_open,
            windows_open=windows_open,
            trunk_open=trunk_open,
            ac_on=bool(hvac_s.get("air_conditioner_on", False)),
            defender_mode=bool(offcar_s.get("defender_mode") or 0),
            pet_mode=bool(offcar_s.get("pet_mode") or 0),
            camping_mode=bool(offcar_s.get("camping_mode") or 0),
            fota_version=fota_s.get("current_version"),
            tire_pressure=TirePressure(
                fl=_parse_tire_pressure(tyre_s, "front_left_wheel_press_bar", "front_left_wheel_press", "frnt_le_whl_press_bar"),
                fr=_parse_tire_pressure(tyre_s, "front_right_wheel_press_bar", "front_right_wheel_press", "frnt_ri_whl_press_bar"),
                rl=_parse_tire_pressure(tyre_s, "rear_left_wheel_press_bar", "rear_left_wheel_press", "re_le_whl_press_bar"),
                rr=_parse_tire_pressure(tyre_s, "rear_right_wheel_press_bar", "rear_right_wheel_press", "re_ri_whl_press_bar"),
            ),
            tire_temp=TireTemp(
                fl=_parse_tire_temp(tyre_s, "front_left_wheel_temp", "frnt_le_whl_temp"),
                fr=_parse_tire_temp(tyre_s, "front_right_wheel_temp", "frnt_ri_whl_temp"),
                rl=_parse_tire_temp(tyre_s, "rear_left_wheel_temp", "re_le_whl_temp"),
                rr=_parse_tire_temp(tyre_s, "rear_right_wheel_temp", "re_ri_whl_temp"),
            ),
            raw_source="firefly_app",
        )

    async def fetch_latest_journey(self) -> Optional[dict[str, Any]]:
        cfg = self._cfg()
        url = (cfg.get("journey_url") or "").strip()
        if not url:
            return None
        _assert_readonly_firefly_url(url, ("/journey_merge/",))
        timeout = float(cfg.get("timeout_sec", 12))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=self._headers(for_gateway=True))
            if resp.status_code != 200:
                return None
            payload = resp.json()
        if payload.get("result_code") != "success":
            return None
        return payload.get("data")

    def _parse_gateway_context(self) -> Optional[tuple[str, str, dict[str, str]]]:
        """从 journey_url 解析出 (base_prefix, vehicle_id, common_query_params)"""
        cfg = self._cfg()
        jurl = (cfg.get("journey_url") or "").strip()
        if not jurl:
            return None
        parsed = urlparse(jurl)
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        vehicle_id = qs.get("vehicle_id") or ""
        if not vehicle_id:
            # 尝试从 status_url 路径提取 vehicle_id
            surl = (cfg.get("status_url") or "").strip()
            parts = urlparse(surl).path.split("/")
            if "vehicle" in parts:
                idx = parts.index("vehicle")
                if idx + 1 < len(parts):
                    vehicle_id = parts[idx + 1]
        if not vehicle_id:
            return None
        base_prefix = f"{parsed.scheme}://{parsed.netloc}/firefly/moat/2000443/api/1/vehicle/{vehicle_id}"
        common = {
            "account_id": qs.get("account_id", ""),
            "origin_app_id": qs.get("origin_app_id", "102042"),
            "token_app_id": qs.get("token_app_id", "102042"),
            "language": qs.get("language", "zh-Hans"),
            "lang": qs.get("lang", "zh-Hans"),
            "hash_type": qs.get("hash_type", "sha256"),
            "app_ver": qs.get("app_ver", "2.11.1"),
        }
        return base_prefix, vehicle_id, common

    async def fetch_month_journeys(self, month: str) -> Optional[dict[str, Any]]:
        ctx = self._parse_gateway_context()
        if not ctx:
            raise ValueError("未配置 journey_url，无法解析网关上下文进行历史行程同步")
        base_prefix, _, common = ctx
        params = {"month": month, "last_month": "", "next_month": "", **common}
        url = f"{base_prefix}/journey_merge/month_journeys?{urlencode(params)}"
        timeout = float(self._cfg().get("timeout_sec", 15))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=self._headers(for_gateway=True))
            if resp.status_code in (401, 403):
                raise FireflyTokenExpiredError(f"Firefly 网关鉴权失败 (HTTP {resp.status_code})")
            resp.raise_for_status()
            payload = resp.json()
        if payload.get("result_code") != "success":
            return None
        return payload.get("data")

    async def fetch_journey_detail(self, journey_id: str) -> Optional[dict[str, Any]]:
        ctx = self._parse_gateway_context()
        if not ctx:
            return None
        base_prefix, _, common = ctx
        url = f"{base_prefix}/journey_merge/{journey_id}?{urlencode(common)}"
        timeout = float(self._cfg().get("timeout_sec", 15))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=self._headers(for_gateway=True))
            if resp.status_code != 200:
                return None
            payload = resp.json()
        if payload.get("result_code") != "success":
            return None
        return payload.get("data")

    async def fetch_charge_order_list(self, list_url: str, authorization: Optional[str] = None) -> dict[str, Any]:
        """严格只读查询 app.firefly.com.cn 官方充电订单列表（优先使用透传鉴权，否则回落到已保存鉴权）。"""
        _assert_readonly_firefly_url(list_url, ("/charge/",))
        headers = self._headers(for_gateway=False)
        if authorization:
            auth = authorization.strip()
            headers["Authorization"] = auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"
        timeout = float(self._cfg().get("timeout_sec", 15))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(list_url, headers=headers)
            if resp.status_code in (401, 403):
                raise FireflyTokenExpiredError(f"Firefly 充电订单列表接口鉴权失败 (HTTP {resp.status_code})，请在系统设置重新粘贴抓包更新签名")
            resp.raise_for_status()
            payload = resp.json()
        if isinstance(payload, dict) and payload.get("result_code") not in (None, "success"):
            raise RuntimeError(f"充电订单列表接口返回异常: {payload.get('message') or payload.get('debug_msg') or payload.get('result_code')}")
        return payload

    async def fetch_charge_order(self, order_url: str, authorization: Optional[str] = None) -> dict[str, Any]:
        """严格只读查询 app.firefly.com.cn 官方充电订单详情"""
        _assert_readonly_firefly_url(order_url, ("/charge/order/",))
        headers = self._headers(for_gateway=False)
        if authorization:
            auth = authorization.strip()
            headers["Authorization"] = auth if auth.lower().startswith("bearer ") else f"Bearer {auth}"
        timeout = float(self._cfg().get("timeout_sec", 15))
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(order_url, headers=headers)
            if resp.status_code in (401, 403):
                raise FireflyTokenExpiredError(f"Firefly 充电订单接口鉴权失败 (HTTP {resp.status_code})")
            resp.raise_for_status()
            payload = resp.json()
        if payload.get("result_code") != "success":
            raise RuntimeError(f"充电订单接口返回异常: {payload.get('message') or payload.get('result_code')}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("充电订单响应中缺少 data 字段")
        return data
