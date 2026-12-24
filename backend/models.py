from datetime import datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

VehicleState = Literal["driving", "charging", "swapping", "parked", "asleep", "offline"]
ChargeType = Literal["dc_fast", "ac_slow", "swap"]


class TirePressure(BaseModel):
    fl: Optional[float] = None  # bar
    fr: Optional[float] = None
    rl: Optional[float] = None
    rr: Optional[float] = None


class TireTemp(BaseModel):
    fl: Optional[float] = None  # °C
    fr: Optional[float] = None
    rl: Optional[float] = None
    rr: Optional[float] = None


class VehicleTelemetry(BaseModel):
    timestamp: datetime = Field(default_factory=datetime.now)
    sample_time_ms: Optional[int] = None
    state: VehicleState = "parked"
    connected: bool = True
    soc: float = Field(..., ge=0, le=100, description="剩余电量百分比 0-100")
    est_range_km: float = Field(..., ge=0, description="CLTC 表显续航 km")
    actual_range_km: Optional[float] = Field(default=None, ge=0, description="动态实际预估续航 km")
    odometer_km: float = Field(..., ge=0, description="总里程 km")
    latitude: float = 31.2304
    longitude: float = 121.4737
    coord_type: Literal["gcj02", "wgs84"] = "gcj02"
    speed_kmh: float = 0.0
    heading: float = 0.0
    power_kw: float = 0.0
    voltage_v: Optional[float] = None
    current_a: Optional[float] = None
    charging_energy_kwh: Optional[float] = None
    # 车端上报的本次充电累计电量（soc_status.chrg_eny）。
    # 充电过程中它是车端自己算出的值，比「SOC 差 × 电池容量」推算准确得多；
    # 充电结束后车端会把它清零，因此只在充电过程中有效。
    session_charge_kwh: Optional[float] = None
    inside_temp_c: Optional[float] = None
    outside_temp_c: Optional[float] = None
    battery_temp_c: Optional[float] = None
    is_charging: bool = False
    is_plugged_in: bool = False
    charge_type: Optional[ChargeType] = None
    charge_limit_soc: int = 100
    locked: bool = True
    doors_open: bool = False
    windows_open: bool = False
    trunk_open: bool = False
    ac_on: bool = False
    defender_mode: bool = False
    pet_mode: bool = False
    camping_mode: bool = False
    fota_version: Optional[str] = None
    tire_pressure: TirePressure = Field(default_factory=TirePressure)
    tire_temp: TireTemp = Field(default_factory=TireTemp)
    address: Optional[str] = None
    raw_source: str = "firefly_app"


class GeofenceCreate(BaseModel):
    name: str
    latitude: float
    longitude: float
    radius_m: float = 250.0
    price_per_kwh: float = 0.65
    category: Literal["home", "work", "charger", "swap_station", "other"] = "other"


class GeofenceItem(GeofenceCreate):
    id: int


class ChargeUpdate(BaseModel):
    charge_type: Optional[ChargeType] = None
    energy_added_kwh: Optional[float] = None
    cost_cny: Optional[float] = None
    location_name: Optional[str] = None
    notes: Optional[str] = None


class ManualChargeCreate(BaseModel):
    started_at: str
    ended_at: str
    charge_type: ChargeType = "swap"
    start_soc: float = 20.0
    end_soc: float = 92.0
    energy_added_kwh: float = 30.3
    cost_cny: float = 45.0
    location_name: str = "蔚来换电站"
    latitude: float = 31.2304
    longitude: float = 121.4737
    notes: str = ""


class TripUpdate(BaseModel):
    notes: Optional[str] = None
    start_address: Optional[str] = None
    end_address: Optional[str] = None


class AdapterConfigUpdate(BaseModel):
    active_adapter: Literal["firefly_app", "simulator", "http_generic", "webhook"] = "firefly_app"
    poll_interval_active_sec: int = Field(default=20, ge=5, le=600)
    poll_interval_idle_sec: int = Field(default=180, ge=15, le=3600)
    vehicle_name: str = "我的萤火虫 firefly"
    # 电池容量/版本不在这里提交：容量由官方行程自动校准，版本由车端数据自动识别，
    # 手动调整请走 PUT /api/v1/settings/battery
    firefly_config: dict[str, Any] = Field(default_factory=dict)
    http_config: dict[str, Any] = Field(default_factory=dict)
    # 允许显式清空（model_fields_set 判断该字段是否被提交）
    webhook_token: str = ""


class BatteryConfigUpdate(BaseModel):
    """电池版本与容量设置。

    battery_pack:
      auto  → 依车端数据自动识别（推荐）
      42.1  → 手动指定 42.1 kWh 磷酸铁锂版（CLTC 420 km）
      60    → 手动指定 60 kWh 三元锂版（CLTC 560 km）
    battery_capacity_override_kwh:
      传数字 → 手动覆盖可用容量（最高优先级）
      传 null → 清除覆盖，回到「实测优先」的自动模式
    """

    battery_pack: Literal["auto", "42.1", "60"] = "auto"
    battery_capacity_override_kwh: Optional[float] = None
    cltc_range_km: Optional[float] = None


class NotifyConfigUpdate(BaseModel):
    enabled: bool = False
    bark_url: str = ""
    wecom_webhook: str = ""
    serverchan_key: str = ""
    custom_webhook_url: str = ""
    notify_charge_complete: bool = True
    notify_swap_complete: bool = True
    notify_low_soc: bool = True
    low_soc_threshold: int = 20
    notify_vampire_drain: bool = True
    vampire_drain_threshold_pct: float = 3.0
    notify_trip_summary: bool = False
    notify_token_expired: bool = True
