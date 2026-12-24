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
  battery_capacity_kwh: number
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
