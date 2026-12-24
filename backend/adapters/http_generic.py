from datetime import datetime
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from backend.adapters.base import BaseAdapter
from backend.db import get_setting
from backend.models import TirePressure, VehicleState, VehicleTelemetry
from backend.security import allowed_upstream_hosts, is_allowed_upstream_host


def extract_path(data: Any, path: str, default: Any = None) -> Any:
    if not path:
        return default
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
    return cur


class GenericHTTPAdapter(BaseAdapter):
    """通用 HTTP JSONPath 适配器：兼容任意自定义接口或第三方中转"""

    name = "http_generic"

    def __init__(self, override_config: Optional[dict[str, Any]] = None) -> None:
        self._override = override_config

    async def fetch(self) -> VehicleTelemetry:
        cfg = self._override if self._override is not None else (get_setting("http_config", {}) or {})
        url = (cfg.get("url") or "").strip()
        if not url:
            raise ValueError("HTTP 适配器 URL 为空")
        method = (cfg.get("method") or "GET").upper()
        if method != "GET":
            raise ValueError("安全策略拦截：FireflyMate 仅允许只读 GET 请求，禁止写入或控车操作")
        # P1 修复（SSRF）：通用适配器同样不得指向任意主机（含内网地址），
        # 除非主机在官方白名单内或由 FIREFLYMATE_ALLOWED_HOSTS 显式放行。
        host = (urlparse(url).hostname or "").lower()
        if not is_allowed_upstream_host(host):
            raise ValueError(
                f"安全策略拦截：主机 '{host}' 不在允许的只读接口白名单内"
                f"（允许：{', '.join(sorted(allowed_upstream_hosts()))}）"
            )
        headers = cfg.get("headers") or {}
        timeout = float(cfg.get("timeout_sec", 10))
        fmap = cfg.get("field_map") or {}

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            payload = resp.json()

        soc = float(extract_path(payload, fmap.get("soc", "soc"), 0.0) or 0.0)
        est_range = float(extract_path(payload, fmap.get("est_range_km", "est_range_km"), soc * 4.2) or 0.0)
        actual_range = extract_path(payload, fmap.get("actual_range_km", ""), None)
        odo = float(extract_path(payload, fmap.get("odometer_km", "odometer_km"), 0.0) or 0.0)
        lat = float(extract_path(payload, fmap.get("latitude", "latitude"), 31.2304) or 31.2304)
        lng = float(extract_path(payload, fmap.get("longitude", "longitude"), 121.4737) or 121.4737)
        speed = float(extract_path(payload, fmap.get("speed_kmh", "speed_kmh"), 0.0) or 0.0)
        power = float(extract_path(payload, fmap.get("power_kw", "power_kw"), 0.0) or 0.0)
        is_charging = bool(extract_path(payload, fmap.get("is_charging", "is_charging"), power > 0.5))

        state: VehicleState = "charging" if is_charging else ("driving" if speed >= 2.0 else "parked")
        return VehicleTelemetry(
            timestamp=datetime.now(),
            state=state,
            soc=soc,
            est_range_km=est_range,
            actual_range_km=float(actual_range) if actual_range is not None else None,
            odometer_km=odo,
            latitude=lat,
            longitude=lng,
            coord_type=cfg.get("coord_type", "gcj02"),
            speed_kmh=speed,
            power_kw=power,
            inside_temp_c=extract_path(payload, fmap.get("inside_temp_c", ""), None),
            outside_temp_c=extract_path(payload, fmap.get("outside_temp_c", ""), None),
            is_charging=is_charging,
            locked=bool(extract_path(payload, fmap.get("locked", ""), True)),
            ac_on=bool(extract_path(payload, fmap.get("ac_on", ""), False)),
            tire_pressure=TirePressure(
                fl=extract_path(payload, fmap.get("tire_fl", ""), None),
                fr=extract_path(payload, fmap.get("tire_fr", ""), None),
                rl=extract_path(payload, fmap.get("tire_rl", ""), None),
                rr=extract_path(payload, fmap.get("tire_rr", ""), None),
            ),
            raw_source="http_generic",
        )
