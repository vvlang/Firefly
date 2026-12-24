from typing import Optional

from backend.adapters.base import BaseAdapter
from backend.models import VehicleTelemetry


class WebhookAdapter(BaseAdapter):
    """被动上报模式：等待 Home Assistant / iOS 快捷指令 POST /api/v1/ingest/telemetry"""

    name = "webhook"

    def __init__(self) -> None:
        self._last: Optional[VehicleTelemetry] = None

    def push(self, telemetry: VehicleTelemetry) -> None:
        self._last = telemetry

    async def fetch(self) -> VehicleTelemetry:
        if self._last is None:
            raise RuntimeError("Webhook 模式等待外部推送数据中")
        return self._last
