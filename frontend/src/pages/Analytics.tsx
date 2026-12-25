import React, { useEffect, useState } from 'react'
import { Activity, BatteryCharging, HeartPulse, Info, Route } from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { api } from '../api/client'
import { ParkedSession } from '../types'

export const Analytics: React.FC = () => {
  const [data, setData] = useState<any>(null)

  useEffect(() => {
    api.getAnalytics().then(setData)
  }, [])

  const bh = data?.battery_health
  const daily = data?.daily || []
  const tempBuckets = data?.temp_buckets || []
  const speedBuckets = data?.speed_buckets || []
  const parked: ParkedSession[] = data?.parked_sessions || []
  const trend: any[] = bh?.trend || []

  const confBadge =
    bh?.confidence === 'high'
      ? 'bg-emerald-500/20 text-emerald-300 border-emerald-500/30'
      : bh?.confidence === 'medium'
      ? 'bg-sky-500/20 text-sky-300 border-sky-500/30'
      : 'bg-amber-500/20 text-amber-300 border-amber-500/30'

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold text-white">电池健康与能耗分析</h1>
        <p className="text-xs text-slate-400 mt-1">
          结合充放电实测样本推算电池参考可用容量与健康度（SOH），并分析每日里程、温度/车速电耗及停放掉电
        </p>
      </div>

      {/* Battery Health Card */}
      {bh && (
        <div className="card-glass p-5 space-y-5 border-[#D4FF00]/20">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <HeartPulse className="w-5 h-5 text-[#D4FF00]" />
              <h2 className="text-base font-semibold text-white">电池健康与参考容量</h2>
              <span className="text-xs px-2 py-0.5 rounded-md bg-slate-800 text-slate-300">
                {bh.battery_pack_label}
              </span>
            </div>
            <span className={`text-xs px-2.5 py-0.5 rounded-full border font-medium ${confBadge}`}>
              {bh.confidence_label} · {bh.total_sample_count} 个有效样本
            </span>
          </div>

          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
            <div className="bg-slate-900/75 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400">参考健康度 (SOH)</div>
              <div className="text-2xl font-bold text-[#D4FF00] mt-1">
                {bh.soh_pct != null ? `${bh.soh_pct.toFixed(1)}%` : '--'}
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                相对新车可用基准 {bh.baseline_usable_kwh} kWh
              </div>
            </div>

            <div className="bg-slate-900/75 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400">推算参考可用容量</div>
              <div className="text-2xl font-bold text-white mt-1">
                {bh.reference_usable_kwh != null ? `${bh.reference_usable_kwh} kWh` : '--'}
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                标称 {bh.nominal_kwh} kWh
                {bh.usable_of_nominal_pct != null ? `（占比 ${bh.usable_of_nominal_pct}%）` : ''}
              </div>
            </div>

            <div className="bg-slate-900/75 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400 flex items-center gap-1">
                <Route className="w-3.5 h-3.5 text-sky-400" />
                行驶放电推算
              </div>
              <div className="text-xl font-bold text-sky-300 mt-1">
                {bh.drive_estimated_kwh != null ? `${bh.drive_estimated_kwh} kWh` : '--'}
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                {bh.drive_sample_count} 次大跨度行程（ΔSOC ≥ 10%）
              </div>
            </div>

            <div className="bg-slate-900/75 border border-slate-800 rounded-xl p-3.5">
              <div className="text-xs text-slate-400 flex items-center gap-1">
                <BatteryCharging className="w-3.5 h-3.5 text-emerald-400" />
                充电充入推算
              </div>
              <div className="text-xl font-bold text-emerald-300 mt-1">
                {bh.charge_estimated_kwh != null ? `${bh.charge_estimated_kwh} kWh` : '--'}
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                {bh.charge_sample_count} 次实测充电（ΔSOC ≥ 15%，已剔除换电）
              </div>
            </div>
          </div>

          {trend.length >= 2 && (
            <div>
              <div className="text-xs font-medium text-slate-300 mb-2.5 flex items-center gap-1.5">
                <Activity className="w-3.5 h-3.5 text-[#D4FF00]" />
                参考可用容量样本趋势 (kWh)
              </div>
              <div className="h-52">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={trend}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                    <XAxis dataKey="date" stroke="#64748B" fontSize={11} />
                    <YAxis
                      stroke="#64748B"
                      fontSize={11}
                      domain={[
                        Math.floor(bh.nominal_kwh * 0.75),
                        Math.ceil(bh.nominal_kwh * 1.05),
                      ]}
                    />
                    <Tooltip
                      contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }}
                      formatter={(value: any, _name: any, item: any) => [
                        `${value} kWh（${item?.payload?.source === 'charge' ? '充电' : '行驶'} · ΔSOC ${item?.payload?.delta_soc}%）`,
                        '推算容量',
                      ]}
                    />
                    <ReferenceLine
                      y={bh.baseline_usable_kwh}
                      stroke="#10B981"
                      strokeDasharray="4 4"
                      label={{ value: `新车可用基准 ${bh.baseline_usable_kwh}`, fill: '#10B981', fontSize: 10, position: 'insideTopRight' }}
                    />
                    <Line
                      type="monotone"
                      dataKey="capacity_kwh"
                      name="参考容量"
                      stroke="#D4FF00"
                      strokeWidth={2}
                      dot={{ r: 3, fill: '#D4FF00' }}
                      activeDot={{ r: 5 }}
                    />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          )}

          <div className="text-[11px] text-slate-400 flex items-start gap-1.5 bg-slate-900/50 rounded-xl px-3 py-2">
            <Info className="w-3.5 h-3.5 text-slate-500 shrink-0 mt-0.5" />
            <span>{bh.method_note}</span>
          </div>
        </div>
      )}

      {/* Daily Distance */}
      <div className="card-glass p-5">
        <div className="text-sm font-semibold text-white mb-4">近 30 日行驶里程 (km)</div>
        {daily.length > 0 ? (
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                <XAxis dataKey="day" stroke="#64748B" fontSize={11} />
                <YAxis stroke="#64748B" fontSize={11} />
                <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                <Bar dataKey="distance_km" name="里程 (km)" fill="#D4FF00" radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="h-40 flex items-center justify-center text-slate-400 text-sm">暂无足够行程数据</div>
        )}
      </div>

      {/* Temp & Speed Buckets */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="card-glass p-5">
          <div className="text-sm font-semibold text-white mb-4">不同温度区间电耗 (kWh/100km)</div>
          {tempBuckets.length > 0 ? (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={tempBuckets}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                  <XAxis dataKey="bucket" stroke="#64748B" fontSize={11} />
                  <YAxis stroke="#64748B" fontSize={11} />
                  <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                  <Bar dataKey="avg_consumption" name="平均电耗" fill="#38BDF8" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-40 flex items-center justify-center text-slate-400 text-sm">积累行程后自动生成温度电耗分布</div>
          )}
        </div>

        <div className="card-glass p-5">
          <div className="text-sm font-semibold text-white mb-4">不同车速区间电耗 (kWh/100km)</div>
          {speedBuckets.length > 0 ? (
            <div className="h-52">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={speedBuckets}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                  <XAxis dataKey="bucket" stroke="#64748B" fontSize={11} />
                  <YAxis stroke="#64748B" fontSize={11} />
                  <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                  <Bar dataKey="avg_consumption" name="平均电耗" fill="#10B981" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-40 flex items-center justify-center text-slate-400 text-sm">积累行程后自动生成车速电耗分布</div>
          )}
        </div>
      </div>

      {/* Vampire Drain Table */}
      <div className="card-glass p-5">
        <div className="text-sm font-semibold text-white mb-3">停放掉电（吸血鬼掉电）追踪</div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-slate-400 border-b border-slate-800">
              <tr>
                <th className="py-2 pr-3">开始停放</th>
                <th className="py-2 pr-3">地点</th>
                <th className="py-2 pr-3">时长</th>
                <th className="py-2 pr-3">电量变化</th>
                <th className="py-2 pr-3">掉电</th>
                <th className="py-2 text-right">日均掉电率</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {parked.length === 0 ? (
                <tr>
                  <td colSpan={6} className="py-6 text-center text-slate-400">
                    暂无停放掉电记录
                  </td>
                </tr>
              ) : (
                parked.map((p) => (
                  <tr key={p.id} className="hover:bg-slate-800/30">
                    <td className="py-2.5 pr-3 text-slate-300">{p.started_at.replace('T', ' ')}</td>
                    <td className="py-2.5 pr-3 text-white">{p.location_name}</td>
                    <td className="py-2.5 pr-3 text-slate-300">{p.duration_hours.toFixed(1)} h</td>
                    <td className="py-2.5 pr-3 text-slate-300">{p.start_soc}% → {p.end_soc ?? p.start_soc}%</td>
                    <td className="py-2.5 pr-3 text-amber-300 font-medium">
                      -{p.soc_drop.toFixed(1)}% ({p.energy_drop_kwh.toFixed(2)} kWh)
                    </td>
                    <td className="py-2.5 text-right text-slate-200">{p.drain_pct_per_day.toFixed(1)}%/天</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  )
}
