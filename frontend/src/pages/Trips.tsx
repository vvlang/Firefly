import React, { useEffect, useMemo, useState } from 'react'
import {
  ArrowLeft,
  Award,
  Calendar,
  Clock,
  Compass,
  Download,
  Gauge,
  List,
  Map as MapIcon,
  MapPin,
  Navigation,
  RefreshCw,
  Route,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../api/client'
import { RouteMap } from '../components/RouteMap'
import { Trip, TripFootprintResponse, TripPoint } from '../types'

type RangePreset = 'all' | '7d' | '30d' | '90d' | 'year' | 'custom'
type ViewMode = 'footprint' | 'detail'

function formatDateInput(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function getPresetDates(preset: RangePreset): { start: string; end: string } {
  const now = new Date()
  const end = formatDateInput(now)
  if (preset === '7d') {
    const s = new Date(now)
    s.setDate(s.getDate() - 6)
    return { start: formatDateInput(s), end }
  }
  if (preset === '30d') {
    const s = new Date(now)
    s.setDate(s.getDate() - 29)
    return { start: formatDateInput(s), end }
  }
  if (preset === '90d') {
    const s = new Date(now)
    s.setDate(s.getDate() - 89)
    return { start: formatDateInput(s), end }
  }
  if (preset === 'year') {
    return { start: `${now.getFullYear()}-01-01`, end }
  }
  return { start: '', end: '' }
}

export const Trips: React.FC = () => {
  const [trips, setTrips] = useState<Trip[]>([])
  const [footprint, setFootprint] = useState<TripFootprintResponse | null>(null)
  const [selected, setSelected] = useState<Trip | null>(null)
  const [points, setPoints] = useState<TripPoint[]>([])
  const [loading, setLoading] = useState(true)
  const [footprintLoading, setFootprintLoading] = useState(true)
  const [detailLoading, setDetailLoading] = useState(false)
  const [mobileShowDetail, setMobileShowDetail] = useState(false)
  const [syncState, setSyncState] = useState<any>(null)

  const [viewMode, setViewMode] = useState<ViewMode>('footprint')
  const [rangePreset, setRangePreset] = useState<RangePreset>('all')
  const [startDate, setStartDate] = useState('')
  const [endDate, setEndDate] = useState('')
  const [cityFilter, setCityFilter] = useState('')

  const loadTrips = async () => {
    setLoading(true)
    try {
      const res = await api.getTrips(1000)
      const list: Trip[] = res.items || []
      setTrips(list)
      if (list.length && !selected) {
        selectTrip(list[0], false)
      }
    } finally {
      setLoading(false)
    }
  }

  const loadFootprint = async (sDate: string, eDate: string, city: string) => {
    setFootprintLoading(true)
    try {
      const res: TripFootprintResponse = await api.getTripsFootprint({
        start_date: sDate || undefined,
        end_date: eDate || undefined,
        city: city || undefined,
      })
      setFootprint(res)
    } finally {
      setFootprintLoading(false)
    }
  }

  const handlePresetChange = (preset: RangePreset) => {
    setRangePreset(preset)
    if (preset === 'custom') return
    const { start, end } = getPresetDates(preset)
    setStartDate(start)
    setEndDate(end)
  }

  const startSync = async () => {
    const res = await api.syncTripHistory()
    setSyncState(res.state)
  }

  useEffect(() => {
    if (!syncState?.running) return
    const timer = setInterval(async () => {
      const st = await api.getTripSyncStatus()
      setSyncState(st)
      if (!st.running) {
        clearInterval(timer)
        loadTrips()
        loadFootprint(startDate, endDate, cityFilter)
      }
    }, 1500)
    return () => clearInterval(timer)
  }, [syncState?.running])

  const selectTrip = async (t: Trip, openOnMobile = true) => {
    setSelected(t)
    if (openOnMobile) {
      setMobileShowDetail(true)
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }
    setDetailLoading(true)
    try {
      const detail = await api.getTripDetail(t.id)
      setPoints(detail.points || [])
    } finally {
      setDetailLoading(false)
    }
  }

  const handleSelectTripById = (tripId: number) => {
    const found = trips.find((t) => t.id === tripId)
    if (found) {
      setViewMode('detail')
      selectTrip(found, true)
    }
  }

  const handleDelete = async (id: number) => {
    await api.deleteTrip(id)
    if (selected?.id === id) {
      setSelected(null)
      setPoints([])
    }
    loadTrips()
    loadFootprint(startDate, endDate, cityFilter)
  }

  useEffect(() => {
    loadTrips()
  }, [])

  useEffect(() => {
    loadFootprint(startDate, endDate, cityFilter)
  }, [startDate, endDate, cityFilter])

  // 按当前时间段和城市过滤后的行程列表
  const filteredTrips = useMemo(() => {
    if (!footprint) return trips
    const idSet = new Set(footprint.trip_ids || [])
    return trips.filter((t) => idSet.has(t.id))
  }, [trips, footprint])

  const provinceCount = useMemo(() => {
    if (!footprint?.cities?.length) return 0
    return new Set(footprint.cities.map((c) => c.province)).size
  }, [footprint])

  const totalHours = footprint ? (footprint.total_duration_min / 60).toFixed(1) : '0.0'

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">行程记录与轨迹足迹</h1>
          <p className="text-xs text-slate-400 mt-1">
            支持按时间段统计总里程、走过的城市与全部行程轨迹叠加，以及单次逐秒回放
          </p>
        </div>
        <button
          onClick={startSync}
          disabled={syncState?.running}
          className="inline-flex items-center gap-2 px-4 py-2 rounded-xl bg-[#D4FF00] text-black font-semibold text-sm hover:brightness-95 disabled:opacity-60 transition shrink-0"
        >
          {syncState?.running ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Download className="w-4 h-4" />}
          {syncState?.running
            ? `同步中 (${syncState.current_month} · 已入库 ${syncState.synced_count})`
            : '一键同步全部历史行程'}
        </button>
      </div>

      {syncState && (syncState.running || syncState.last_finished_at || syncState.error) && (
        <div className="card-glass px-4 py-3 text-xs flex flex-wrap items-center justify-between gap-2 text-slate-300">
          <span>
            {syncState.error
              ? `❌ 同步失败：${syncState.error}`
              : syncState.running
              ? `正在扫描 ${syncState.current_month}（已扫描 ${syncState.months_scanned} 个月，发现 ${syncState.total_found} 条，新同步 ${syncState.synced_count} 条，跳过 ${syncState.skipped_count} 条）...`
              : `✅ 历史同步完成：扫描 ${syncState.months_scanned} 个月，共 ${syncState.total_found} 条，本次新增/补全 ${syncState.synced_count} 条`}
          </span>
        </div>
      )}

      {/* Time Range Filter + View Switcher */}
      <div className="card-glass p-4 space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
          {/* Date presets + custom range */}
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs text-slate-400 mr-1">
              <Calendar className="w-3.5 h-3.5 text-[#D4FF00]" />
              时间段：
            </span>
            {(
              [
                ['all', '全部'],
                ['7d', '近 7 天'],
                ['30d', '近 30 天'],
                ['90d', '近 90 天'],
                ['year', '今年'],
              ] as [RangePreset, string][]
            ).map(([key, label]) => (
              <button
                key={key}
                onClick={() => handlePresetChange(key)}
                className={`px-2.5 py-1 rounded-lg text-xs font-medium transition ${
                  rangePreset === key
                    ? 'bg-[#D4FF00] text-black'
                    : 'bg-slate-800/80 text-slate-300 hover:bg-slate-700'
                }`}
              >
                {label}
              </button>
            ))}

            <div className="flex items-center gap-1.5 text-xs ml-1">
              <input
                type="date"
                value={startDate}
                min={footprint?.date_min || undefined}
                max={endDate || footprint?.date_max || undefined}
                onChange={(e) => {
                  setRangePreset('custom')
                  setStartDate(e.target.value)
                }}
                className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-slate-200 text-xs focus:outline-none focus:border-[#D4FF00]"
              />
              <span className="text-slate-500">至</span>
              <input
                type="date"
                value={endDate}
                min={startDate || footprint?.date_min || undefined}
                max={footprint?.date_max || undefined}
                onChange={(e) => {
                  setRangePreset('custom')
                  setEndDate(e.target.value)
                }}
                className="bg-slate-900 border border-slate-700 rounded-lg px-2 py-1 text-slate-200 text-xs focus:outline-none focus:border-[#D4FF00]"
              />
              {(startDate || endDate) && (
                <button
                  onClick={() => handlePresetChange('all')}
                  className="p-1 rounded-lg text-slate-400 hover:text-white hover:bg-slate-800"
                  title="重置时间段"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          </div>

          {/* View Mode Toggle */}
          <div className="inline-flex rounded-xl bg-slate-900/90 p-1 border border-slate-800 self-start">
            <button
              onClick={() => setViewMode('footprint')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                viewMode === 'footprint'
                  ? 'bg-[#D4FF00] text-black'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <MapIcon className="w-3.5 h-3.5" />
              全部轨迹足迹
            </button>
            <button
              onClick={() => setViewMode('detail')}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                viewMode === 'detail'
                  ? 'bg-[#D4FF00] text-black'
                  : 'text-slate-300 hover:text-white'
              }`}
            >
              <List className="w-3.5 h-3.5" />
              单次行程明细 ({filteredTrips.length})
            </button>
          </div>
        </div>

        {/* Summary KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          <div className="bg-slate-900/70 border border-slate-800/80 rounded-xl p-3.5">
            <div className="text-xs text-slate-400 flex items-center gap-1.5">
              <Route className="w-3.5 h-3.5 text-[#D4FF00]" />
              区间总里程
            </div>
            <div className="text-2xl font-bold text-white mt-1">
              {footprint ? footprint.total_distance_km.toLocaleString() : '--'}{' '}
              <span className="text-xs font-normal text-slate-400">km</span>
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              共 {footprint?.total_trips ?? 0} 次行程
              {cityFilter ? ` · 仅 ${cityFilter}` : ''}
            </div>
          </div>

          <div className="bg-slate-900/70 border border-slate-800/80 rounded-xl p-3.5">
            <div className="text-xs text-slate-400 flex items-center gap-1.5">
              <Compass className="w-3.5 h-3.5 text-sky-400" />
              走过的城市
            </div>
            <div className="text-2xl font-bold text-sky-400 mt-1">
              {footprint?.cities.length ?? 0}{' '}
              <span className="text-xs font-normal text-slate-400">座</span>
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              覆盖 {provinceCount} 个省/直辖市
            </div>
          </div>

          <div className="bg-slate-900/70 border border-slate-800/80 rounded-xl p-3.5">
            <div className="text-xs text-slate-400 flex items-center gap-1.5">
              <Clock className="w-3.5 h-3.5 text-emerald-400" />
              累计驾驶时长
            </div>
            <div className="text-2xl font-bold text-white mt-1">
              {totalHours}{' '}
              <span className="text-xs font-normal text-slate-400">小时</span>
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              约 {Math.round(footprint?.total_duration_min ?? 0)} 分钟
            </div>
          </div>

          <div className="bg-slate-900/70 border border-slate-800/80 rounded-xl p-3.5">
            <div className="text-xs text-slate-400 flex items-center gap-1.5">
              <Zap className="w-3.5 h-3.5 text-[#D4FF00]" />
              区间平均电耗
            </div>
            <div className="text-2xl font-bold text-[#D4FF00] mt-1">
              {footprint && footprint.avg_consumption > 0 ? footprint.avg_consumption : '--'}{' '}
              <span className="text-xs font-normal text-slate-400">kWh/100km</span>
            </div>
            <div className="text-[11px] text-slate-500 mt-0.5">
              累计耗电 {footprint?.total_energy_kwh ?? 0} kWh
            </div>
          </div>
        </div>

        {/* Visited Cities Pill Bar */}
        {footprint && footprint.cities.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-800/80">
            <span className="text-xs text-slate-400 flex items-center gap-1 mr-1">
              <MapPin className="w-3.5 h-3.5 text-sky-400" />
              足迹城市：
            </span>
            <button
              onClick={() => setCityFilter('')}
              className={`px-2.5 py-1 rounded-full text-xs transition ${
                !cityFilter
                  ? 'bg-sky-400/20 text-sky-300 border border-sky-400/50 font-medium'
                  : 'bg-slate-800/80 text-slate-400 border border-transparent hover:text-slate-200'
              }`}
            >
              全部 ({footprint.cities.length})
            </button>
            {footprint.cities.map((c) => {
              const active = cityFilter === c.city
              return (
                <button
                  key={c.city}
                  onClick={() => setCityFilter(active ? '' : c.city)}
                  title={`${c.province} · ${c.city}，共 ${c.visit_count} 次行程经过（最近：${(c.last_visited_at || '').slice(0, 10)}）`}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs transition ${
                    active
                      ? 'bg-[#D4FF00] text-black font-semibold'
                      : 'bg-slate-800/80 text-slate-200 border border-slate-700/70 hover:border-sky-400/60'
                  }`}
                >
                  <span>{c.city}</span>
                  <span className={`text-[10px] ${active ? 'text-black/70' : 'text-slate-400'}`}>
                    {c.visit_count}次
                  </span>
                </button>
              )
            })}
          </div>
        )}
      </div>

      {/* Mode 1: All Tracks Footprint Map */}
      {viewMode === 'footprint' && (
        <div className="card-glass p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div className="flex items-center gap-2 text-slate-200 font-medium">
              <MapIcon className="w-4 h-4 text-[#D4FF00]" />
              <span>
                时间段全部轨迹叠加（共绘制 {footprint?.tracks.length ?? 0} 条轨迹）
              </span>
              {footprintLoading && <span className="text-[#D4FF00]">加载轨迹中...</span>}
            </div>
            <span className="text-slate-400">
              悬停轨迹高亮 · 点击任意轨迹可查看并跳转至该次行程详情
            </span>
          </div>

          <RouteMap
            height="460px"
            tracks={footprint?.tracks || []}
            cityMarkers={
              cityFilter
                ? (footprint?.cities || []).filter((c) => c.city === cityFilter)
                : footprint?.cities || []
            }
            onSelectTrip={handleSelectTripById}
          />
        </div>
      )}

      {/* Mode 2: Single Trip List & Detail */}
      {viewMode === 'detail' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Trip List */}
          <div
            className={`${
              mobileShowDetail ? 'hidden lg:block' : 'block'
            } lg:col-span-5 space-y-2.5 lg:max-h-[75vh] lg:overflow-y-auto pr-1`}
          >
            {loading ? (
              <div className="card-glass p-6 text-center text-slate-400 text-sm">加载行程中...</div>
            ) : filteredTrips.length === 0 ? (
              <div className="card-glass p-6 text-center text-slate-400 text-sm">
                当前筛选条件下暂无行程记录。
              </div>
            ) : (
              filteredTrips.map((t) => {
                const isSel = selected?.id === t.id
                return (
                  <div
                    key={t.id}
                    onClick={() => selectTrip(t)}
                    className={`card-glass p-4 cursor-pointer transition ${
                      isSel ? 'border-[#D4FF00] bg-[#171E27]' : 'hover:border-slate-700'
                    }`}
                  >
                    <div className="flex items-center justify-between text-xs text-slate-400 mb-2">
                      <span>{t.started_at.replace('T', ' ')}</span>
                      <button
                        onClick={(e) => {
                          e.stopPropagation()
                          handleDelete(t.id)
                        }}
                        className="text-slate-500 hover:text-rose-400 p-1"
                        title="删除行程"
                      >
                        <Trash2 className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    <div className="space-y-1 text-sm">
                      <div className="flex items-center gap-2 text-slate-200 truncate">
                        <span className="w-2 h-2 rounded-full bg-emerald-400 shrink-0" />
                        <span className="truncate">{t.start_address || '起点'}</span>
                      </div>
                      <div className="flex items-center gap-2 text-white font-medium truncate">
                        <span className="w-2 h-2 rounded-full bg-[#D4FF00] shrink-0" />
                        <span className="truncate">{t.end_address || '终点'}</span>
                      </div>
                    </div>
                    <div className="grid grid-cols-3 gap-2 mt-3 pt-2.5 border-t border-slate-800/80 text-xs">
                      <div>
                        <span className="text-slate-400">里程 </span>
                        <span className="text-white font-semibold">{t.distance_km} km</span>
                      </div>
                      <div>
                        <span className="text-slate-400">时长 </span>
                        <span className="text-white font-semibold">{Math.round(t.duration_min)} min</span>
                      </div>
                      <div className="text-right">
                        <span className="text-[#D4FF00] font-semibold">
                          {t.consumption_kwh_per_100km > 0
                            ? `${t.consumption_kwh_per_100km} kWh`
                            : `${t.avg_speed_kmh} km/h`}
                        </span>
                      </div>
                    </div>
                  </div>
                )
              })
            )}
          </div>

          {/* Trip Detail */}
          <div className={`${mobileShowDetail ? 'block' : 'hidden lg:block'} lg:col-span-7 space-y-4`}>
            {mobileShowDetail && (
              <button
                onClick={() => setMobileShowDetail(false)}
                className="lg:hidden inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-slate-800 text-slate-200 text-xs font-medium hover:bg-slate-700"
              >
                <ArrowLeft className="w-3.5 h-3.5" />
                返回行程列表
              </button>
            )}
            {selected ? (
              <>
                <div className="card-glass p-4 space-y-4">
                  {detailLoading && <div className="text-xs text-[#D4FF00]">正在加载轨迹点...</div>}
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <div className="text-sm font-semibold text-white flex items-center gap-2">
                        <Navigation className="w-4 h-4 text-[#D4FF00]" />
                        {selected.start_address} → {selected.end_address}
                      </div>
                      <div className="text-xs text-slate-400 mt-0.5">
                        {selected.started_at.replace('T', ' ')} ~ {selected.ended_at?.replace('T', ' ') || '进行中'}
                      </div>
                    </div>
                    <div className="flex items-center gap-2 text-xs flex-wrap">
                      {selected.evaluation && (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-[#D4FF00]/15 text-[#D4FF00] font-medium">
                          <Award className="w-3.5 h-3.5" />
                          {selected.evaluation}
                        </span>
                      )}
                      <span className="px-2 py-1 rounded-lg bg-slate-800 text-slate-300">
                        急加速 {selected.rapid_accel} · 急减速 {selected.rapid_decel} · 急转弯 {selected.rapid_swerve}
                      </span>
                    </div>
                  </div>

                  <RouteMap
                    height="300px"
                    points={
                      points.length >= 2
                        ? points
                        : [
                            { latitude: selected.start_lat, longitude: selected.start_lng },
                            ...(selected.end_lat && selected.end_lng
                              ? [{ latitude: selected.end_lat, longitude: selected.end_lng }]
                              : []),
                          ]
                    }
                  />

                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                    <div className="bg-slate-900/70 rounded-xl p-3">
                      <div className="text-slate-400 flex items-center gap-1">
                        <MapPin className="w-3.5 h-3.5" /> 行程里程
                      </div>
                      <div className="text-lg font-bold text-white mt-1">{selected.distance_km} km</div>
                    </div>
                    <div className="bg-slate-900/70 rounded-xl p-3">
                      <div className="text-slate-400 flex items-center gap-1">
                        <Clock className="w-3.5 h-3.5" /> 耗时
                      </div>
                      <div className="text-lg font-bold text-white mt-1">{Math.round(selected.duration_min)} min</div>
                    </div>
                    <div className="bg-slate-900/70 rounded-xl p-3">
                      <div className="text-slate-400 flex items-center gap-1">
                        <Gauge className="w-3.5 h-3.5" /> 均速 / 极速
                      </div>
                      <div className="text-lg font-bold text-white mt-1">
                        {selected.avg_speed_kmh} / <span className="text-[#D4FF00]">{selected.max_speed_kmh}</span>
                      </div>
                    </div>
                    <div className="bg-slate-900/70 rounded-xl p-3">
                      <div className="text-slate-400 flex items-center gap-1">
                        <Zap className="w-3.5 h-3.5" /> 百公里电耗
                      </div>
                      <div className="text-lg font-bold text-[#D4FF00] mt-1">
                        {selected.consumption_kwh_per_100km > 0 ? `${selected.consumption_kwh_per_100km} kWh` : '--'}
                      </div>
                    </div>
                  </div>

                  {(selected.energy_used_kwh > 0 || selected.dri_eng_pct != null) && (
                    <div className="bg-slate-900/60 border border-slate-800/80 rounded-xl p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                      <span className="text-slate-300">
                        电量：<strong className="text-white">{selected.start_soc}% → {selected.end_soc ?? '--'}%</strong>
                        {' · '}耗电 <strong className="text-[#D4FF00]">{selected.energy_used_kwh} kWh</strong>
                      </span>
                      <div className="flex flex-wrap gap-2 text-[11px]">
                        {selected.dri_eng_pct != null && (
                          <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-200">
                            驱动 {selected.dri_eng_pct}%
                          </span>
                        )}
                        {selected.reg_eng_pct != null && (
                          <span className="px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300">
                            动能回收 {selected.reg_eng_pct}%
                          </span>
                        )}
                        {selected.hv_ass_eng_pct != null && (
                          <span className="px-2 py-0.5 rounded bg-sky-500/15 text-sky-300">
                            空调/高压 {selected.hv_ass_eng_pct}%
                          </span>
                        )}
                        {selected.lv_ass_eng_pct != null && (
                          <span className="px-2 py-0.5 rounded bg-slate-800 text-slate-300">
                            低压电器 {selected.lv_ass_eng_pct}%
                          </span>
                        )}
                      </div>
                    </div>
                  )}
                </div>

                {points.length > 2 && (
                  <div className="card-glass p-4 space-y-4">
                    <div>
                      <div className="text-sm font-medium text-slate-200 mb-3">车速与剩余电量曲线</div>
                      <div className="h-48">
                        <ResponsiveContainer width="100%" height="100%">
                          <AreaChart data={points.map((p) => ({ ...p, time: p.timestamp.slice(11, 16) }))}>
                            <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                            <XAxis dataKey="time" stroke="#64748B" fontSize={11} />
                            <YAxis yAxisId="left" stroke="#D4FF00" fontSize={11} />
                            <YAxis yAxisId="right" orientation="right" stroke="#38BDF8" fontSize={11} domain={[0, 100]} />
                            <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                            <Area
                              yAxisId="left"
                              type="monotone"
                              dataKey="speed_kmh"
                              name="车速 (km/h)"
                              stroke="#D4FF00"
                              fill="#D4FF00"
                              fillOpacity={0.18}
                            />
                            <Area
                              yAxisId="right"
                              type="monotone"
                              dataKey="soc"
                              name="SOC (%)"
                              stroke="#38BDF8"
                              fill="#38BDF8"
                              fillOpacity={0.12}
                            />
                          </AreaChart>
                        </ResponsiveContainer>
                      </div>
                    </div>
                    {points.some((p) => p.outside_temp_c != null || Math.abs(p.power_kw || 0) > 0.1) && (
                      <div className="pt-3 border-t border-slate-800/80">
                        <div className="text-sm font-medium text-slate-200 mb-3">环境温度与估算功率曲线</div>
                        <div className="h-44">
                          <ResponsiveContainer width="100%" height="100%">
                            <AreaChart
                              data={points.map((p) => ({
                                ...p,
                                time: p.timestamp.slice(11, 16),
                                power_abs: Math.abs(p.power_kw || 0),
                              }))}
                            >
                              <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                              <XAxis dataKey="time" stroke="#64748B" fontSize={11} />
                              <YAxis yAxisId="left" stroke="#F59E0B" fontSize={11} />
                              <YAxis yAxisId="right" orientation="right" stroke="#10B981" fontSize={11} />
                              <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                              <Area
                                yAxisId="left"
                                type="monotone"
                                dataKey="outside_temp_c"
                                name="车外温度 (°C)"
                                stroke="#F59E0B"
                                fill="#F59E0B"
                                fillOpacity={0.14}
                              />
                              <Area
                                yAxisId="right"
                                type="monotone"
                                dataKey="power_abs"
                                name="区间功耗 (kW)"
                                stroke="#10B981"
                                fill="#10B981"
                                fillOpacity={0.14}
                              />
                            </AreaChart>
                          </ResponsiveContainer>
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </>
            ) : (
              <div className="card-glass p-10 text-center text-slate-400 text-sm">
                选择左侧任意行程查看轨迹与曲线
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
