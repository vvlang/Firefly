import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("FIREFLYMATE_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH = Path(os.getenv("FIREFLYMATE_DB_PATH", str(DATA_DIR / "fireflymate.db")))
STATIC_DIR = Path(os.getenv("FIREFLYMATE_STATIC_DIR", str(BASE_DIR / "frontend" / "dist")))

# firefly 萤火虫默认车辆规格（默认按 42.1 kWh 磷酸铁锂版，CLTC 420 km）
# 60 kWh 三元锂版由车端数据自动识别，无需改这里
DEFAULT_VEHICLE_NAME = os.getenv("FIREFLYMATE_VEHICLE_NAME", "我的萤火虫 firefly")
DEFAULT_BATTERY_PACK = os.getenv("FIREFLYMATE_BATTERY_PACK", "42.1")
DEFAULT_BATTERY_CAPACITY_KWH = float(os.getenv("FIREFLYMATE_BATTERY_KWH", "42.1"))
DEFAULT_CLTC_RANGE_KM = float(os.getenv("FIREFLYMATE_CLTC_RANGE_KM", "420.0"))
DEFAULT_POLL_INTERVAL_SEC = int(os.getenv("FIREFLYMATE_POLL_INTERVAL", "15"))
DEFAULT_ADAPTER = os.getenv("FIREFLYMATE_ADAPTER", "simulator")
HOST = os.getenv("FIREFLYMATE_HOST", "0.0.0.0")
PORT = int(os.getenv("FIREFLYMATE_PORT", "8090"))
