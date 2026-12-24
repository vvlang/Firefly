import React, { useEffect, useState } from 'react'
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../api/client'
import { ParkedSession } from '../types'

export const Analytics: React.FC = () => {
  const [data, setData] = useState<any>(null)

  useEffect(() => {
    api.getAnalytics().then(setData)
  }, [])

  const daily = data?.daily || []
  const tempBuckets = data?.temp_buckets || []
  const speedBuckets = data?.speed_buckets || []
  const parked: ParkedSession[] = data?.parked_sessions || []

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-2xl font-bold text-white">能耗与停放掉电分析</h1>
        <p className="text-xs text-slate-400 mt-1">按日统计里程与电耗，分析环境温度、平均车速及停放休眠掉电表现</p>
      </div>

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
