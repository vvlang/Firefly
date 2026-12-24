from abc import ABC, abstractmethod
from typing import Any, Optional

from backend.models import VehicleTelemetry


class BaseAdapter(ABC):
    name: str = "base"

    @abstractmethod
    async def fetch(self) -> VehicleTelemetry:
        """拉取一帧标准化车辆遥测数据"""
        raise NotImplementedError

    async def fetch_latest_journey(self) -> Optional[dict[str, Any]]:
        """可选：拉取官方最新行程摘要（用于中文 POI 回填与漏行程补全）"""
        return None
