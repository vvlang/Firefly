export interface VehicleSnapshot {
  id: number
  timestamp: string
  sample_time_ms?: number
  state: 'driving' | 'charging' | 'swapping' | 'parked' | 'asleep' | 'offline'
  connected: number
  soc: number
  est_range_km: number
  actual_range_km?: number | null
  odometer_km: number
  latitude: number
  longitude: number
  speed_kmh: number
  power_kw: number
  inside_temp_c?: number | null
  outside_temp_c?: number | null
  battery_temp_c?: number | null
  is_charging: number
  is_plugged_in: number
  locked: number
  doors_open: number
  windows_open: number
  trunk_open: number
  ac_on: number
  defender_mode: number
  pet_mode: number
  camping_mode: number
  fota_version?: string | null
  tire_fl?: number | null
  tire_fr?: number | null
  tire_rl?: number | null
  tire_rr?: number | null
  tire_temp_fl?: number | null
  tire_temp_fr?: number | null
  tire_temp_rl?: number | null
  tire_temp_rr?: number | null
  address?: string | null
  raw_source: string
}

export interface VehicleStatusResponse {
  vehicle_name: string
  /** 电池版本标识：'42.1'（磷酸铁锂）/ '60'（三元锂） */
  battery_pack: string
  battery_pack_label: string
  /** 化学体系简写：LFP / NMC */
  battery_chemistry: string
  battery_chemistry_label: string
  /** 用户是否手动锁定了电池版本 */
  battery_pack_user_set: boolean
  /** 自动识别到的版本（未识别时为 null） */
  battery_pack_detected?: string | null
  /** 标称（设计）容量 kWh */
  battery_capacity_nominal_kwh: number
  /** 官方行程实测校准出的可用容量（未校准时为 null） */
  battery_capacity_measured_kwh?: number | null
  /** 用户手动覆盖的可用容量（未覆盖时为 null） */
  battery_capacity_override_kwh?: number | null
  /** 实际用于能耗/功率计算的容量 kWh */
  battery_capacity_effective_kwh: number
  /** 生效容量来源：override / measured / estimated */
  battery_capacity_source: 'override' | 'measured' | 'estimated'
  cltc_range_km: number
  active_adapter: string
  last_poll_at?: string | null
  last_error?: string | null
  basic_stats?: { days?: number; mileage?: number }
  snapshot: VehicleSnapshot | null
  summary: {
    total_trips: number
    total_trip_km: number
    avg_consumption: number
    total_charge_sessions: number
    total_energy_kwh: number
    total_cost_cny: number
    swap_count: number
  }
}

export interface Trip {
  id: number
  external_trip_id?: string | null
  started_at: string
  ended_at?: string | null
  status: string
  start_soc: number
  end_soc?: number | null
  distance_km: number
  duration_min: number
  energy_used_kwh: number
  consumption_kwh_per_100km: number
  avg_speed_kmh: number
  max_speed_kmh: number
  rapid_accel: number
  rapid_decel: number
  rapid_swerve: number
  dri_eng_pct?: number | null
  reg_eng_pct?: number | null
  hv_ass_eng_pct?: number | null
  lv_ass_eng_pct?: number | null
  evaluation?: string | null
  avg_outside_temp_c?: number | null
  start_lat: number
  start_lng: number
  end_lat?: number | null
  end_lng?: number | null
  start_address?: string | null
  end_address?: string | null
  notes?: string
}

export interface TripPoint {
  id: number
  timestamp: string
  latitude: number
  longitude: number
  speed_kmh: number
  soc: number
  power_kw: number
  outside_temp_c?: number | null
}

export interface VisitedCity {
  city: string
  province: string
  lat: number
  lng: number
  visit_count: number
  first_visited_at: string
  last_visited_at: string
}

export interface FootprintTrack {
  trip_id: number
  started_at: string
  ended_at?: string | null
  start_address?: string | null
  end_address?: string | null
  distance_km: number
  duration_min: number
  consumption_kwh_per_100km: number
  cities: string[]
  points: [number, number][]
}

export interface TripFootprintResponse {
  start_date?: string | null
  end_date?: string | null
  city_filter?: string | null
  date_min?: string | null
  date_max?: string | null
  total_trips: number
  total_distance_km: number
  total_duration_min: number
  total_energy_kwh: number
  avg_consumption: number
  cities: VisitedCity[]
  tracks: FootprintTrack[]
  trip_ids: number[]
}

export interface ChargeSession {
  id: number
  external_order_id?: string | null
  started_at: string
  ended_at?: string | null
  status: string
  charge_type: 'dc_fast' | 'ac_slow' | 'swap'
  start_soc: number
  end_soc?: number | null
  energy_added_kwh: number
  max_power_kw: number
  avg_power_kw: number
  duration_min: number
  cost_cny: number
  electricity_price?: number | null
  service_price?: number | null
  price_per_kwh: number
  operator_name?: string | null
  spot_name?: string | null
  charge_model?: string | null
  latitude: number
  longitude: number
  location_name: string
  outside_temp_c?: number | null
  notes?: string
  /**
   * 数据来源：
   * - official：官方充电订单实测（度数与费用都是官方账单）
   * - vehicle：车端遥测实测（充电过程中车端上报的本次充电电量）
   * - estimated：由 SOC 差推算的估算值（第三方充电无官方订单时）
   */
  data_source?: 'official' | 'vehicle' | 'estimated' | null
}

export interface ChargePoint {
  id: number
  timestamp: string
  soc: number
  power_kw: number
  voltage_v?: number | null
  current_a?: number | null
  est_range_km: number
}

export interface ParkedSession {
  id: number
  started_at: string
  ended_at?: string | null
  status: string
  start_soc: number
  end_soc?: number | null
  soc_drop: number
  energy_drop_kwh: number
  duration_hours: number
  drain_pct_per_day: number
  location_name: string
  avg_outside_temp_c?: number | null
}

export interface Geofence {
  id: number
  name: string
  latitude: number
  longitude: number
  radius_m: number
  price_per_kwh: number
  category: 'home' | 'work' | 'charger' | 'swap_station' | 'other'
}
