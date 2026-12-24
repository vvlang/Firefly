import React, { useEffect, useState } from 'react'
import { BatteryCharging, CheckCircle2, FileDown, Plus, RefreshCw, Trash2, Zap } from 'lucide-react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../api/client'
import { ChargePoint, ChargeSession } from '../types'

const TYPE_LABEL: Record<string, { text: string; cls: string }> = {
  dc_fast: { text: '直流快充', cls: 'bg-sky-500/20 text-sky-300' },
  ac_slow: { text: '交流家充/慢充', cls: 'bg-indigo-500/20 text-indigo-300' },
  swap: { text: '蔚来换电', cls: 'bg-emerald-500/20 text-emerald-300' },
}

export const Energy: React.FC = () => {
  const [filter, setFilter] = useState('')
  const [items, setItems] = useState<ChargeSession[]>([])
  const [selected, setSelected] = useState<ChargeSession | null>(null)
  const [points, setPoints] = useState<ChargePoint[]>([])
  const [showAdd, setShowAdd] = useState(false)
  const [showImport, setShowImport] = useState(false)
  const [importText, setImportText] = useState('')
  const [importing, setImporting] = useState(false)
  const [importMsg, setImportMsg] = useState<string | null>(null)
  const [form, setForm] = useState({
    charge_type: 'swap',
    location_name: '蔚来换电站',
    start_soc: 22,
    end_soc: 93,
    energy_added_kwh: 29.9,
    cost_cny: 42.0,
    notes: '',
  })

  const load = async (t = filter, preferSelectId?: number) => {
    const res = await api.getCharges(t)
    const list: ChargeSession[] = res.items || []
    setItems(list)
    if (preferSelectId) {
      const hit = list.find((i) => i.id === preferSelectId)
      if (hit) {
        selectSession(hit)
        return
      }
    }
    if (list.length && (!selected || !list.some((i) => i.id === selected.id))) {
      selectSession(list[0])
    }
  }

  const selectSession = async (s: ChargeSession) => {
    setSelected(s)
    const detail = await api.getChargeDetail(s.id)
    setPoints(detail.points || [])
  }

  const handleImport = async () => {
    if (!importText.trim()) return
    setImporting(true)
    setImportMsg(null)
    try {
      const res = await api.importChargeCapture(importText)
      if (res.ok && res.session) {
        const actionLabel = res.action === 'created' ? '新增入账' : res.action === 'merged' ? '已融合补全' : '已更新'
        setImportMsg(
          `✅ ${actionLabel}：${res.session.location_name} · ${res.session.energy_added_kwh} kWh · ¥${Number(res.session.cost_cny).toFixed(2)}`
        )
        setImportText('')
        setShowImport(false)
        await load(filter, res.session.id)
      } else {
        setImportMsg(`❌ 导入失败：${res.error}`)
      }
    } catch (e: any) {
      setImportMsg(`❌ 导入失败：${e.message}`)
    } finally {
      setImporting(false)
    }
  }

  const handleAdd = async (e: React.FormEvent) => {
    e.preventDefault()
    const now = new Date()
    const start = new Date(now.getTime() - (form.charge_type === 'swap' ? 5 : 40) * 60000)
    await api.createCharge({
      ...form,
      started_at: start.toISOString().slice(0, 19),
      ended_at: now.toISOString().slice(0, 19),
    })
    setShowAdd(false)
    load()
  }

  const handleDelete = async (id: number) => {
    await api.deleteCharge(id)
    if (selected?.id === id) {
      setSelected(null)
      setPoints([])
    }
    load()
  }

  useEffect(() => {
    load(filter)
  }, [filter])

  const totalKwh = items.reduce((s, i) => s + i.energy_added_kwh, 0)
  const totalCost = items.reduce((s, i) => s + i.cost_cny, 0)

  const formatSoc = (c: ChargeSession) => {
    if (c.end_soc != null && (c.start_soc > 0 || c.end_soc > 0)) {
      return `${c.start_soc}% → ${c.end_soc}%`
    }
    return c.charge_model || '官方订单'
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold text-white">充电与换电账本</h1>
          <p className="text-xs text-slate-400 mt-1">支持自动识别快充/家充/换电，及一键导入 firefly 官方充电订单（含电费与服务费拆解）</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            onClick={() => {
              setShowImport((v) => !v)
              setShowAdd(false)
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-[#D4FF00] border border-[#D4FF00]/30 font-semibold text-sm"
          >
            <FileDown className="w-4 h-4" />
            导入官方订单
          </button>
          <button
            onClick={() => {
              setShowAdd((v) => !v)
              setShowImport(false)
            }}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#D4FF00] text-black font-semibold text-sm hover:brightness-95"
          >
            <Plus className="w-4 h-4" />
            手动补录
          </button>
        </div>
      </div>

      {importMsg && (
        <div
          className={`card-glass px-4 py-3 text-xs flex items-center gap-2 ${
            importMsg.startsWith('✅')
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-200'
              : 'border-rose-500/40 bg-rose-500/10 text-rose-200'
          }`}
        >
          {importMsg.startsWith('✅') && <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />}
          <span>{importMsg}</span>
        </div>
      )}

      {/* Import Official Charge Order Panel */}
      {showImport && (
        <div className="card-glass p-4 space-y-3 border-[#D4FF00]/30">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-white">一键导入官方充电订单（Stream 抓包 / JSON）</div>
              <div className="text-xs text-slate-400 mt-0.5">
                在 Stream 中复制包含 <code className="text-slate-300">app.firefly.com.cn/.../charge/order/...</code> 的整段抓包文本粘贴到下方，系统自动解析充电度数、电费、服务费、站名与桩位并幂等入账（严格只读，也可通过 Stash 覆写自动同步）。
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={handleImport}
                disabled={importing || !importText.trim()}
                className="px-4 py-1.5 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs disabled:opacity-50"
              >
                {importing ? '导入中...' : '识别并入账'}
              </button>
              <button
                onClick={() => setShowImport(false)}
                className="px-3 py-1.5 rounded-xl bg-slate-800 text-slate-300 text-xs"
              >
                取消
              </button>
            </div>
          </div>
          <textarea
            rows={4}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            placeholder="在此粘贴包含 app.firefly.com.cn/cas/app/api/v1/charge/order/... 的 Stream 抓包全文或响应 JSON..."
            className="w-full bg-slate-950/90 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-200 font-mono focus:border-[#D4FF00] outline-none"
          />
        </div>
      )}

      {/* Filter & Totals */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs">
          {[
            { k: '', label: '全部' },
            { k: 'dc_fast', label: '直流快充' },
            { k: 'ac_slow', label: '交流慢充' },
            { k: 'swap', label: '蔚来换电' },
          ].map((b) => (
            <button
              key={b.k}
              onClick={() => setFilter(b.k)}
              className={`px-3 py-1.5 rounded-xl font-medium transition ${
                filter === b.k ? 'bg-[#D4FF00] text-black' : 'bg-slate-800/80 text-slate-300 hover:bg-slate-700'
              }`}
            >
              {b.label}
            </button>
          ))}
        </div>
        <div className="text-xs text-slate-300 flex items-center gap-4">
          <span>累计补能：<strong className="text-[#D4FF00]">{totalKwh.toFixed(2)} kWh</strong></span>
          <span>累计费用：<strong className="text-white">¥{totalCost.toFixed(2)}</strong></span>
        </div>
      </div>

      {/* Add Manual Form */}
      {showAdd && (
        <form onSubmit={handleAdd} className="card-glass p-4 grid grid-cols-1 sm:grid-cols-3 gap-3 text-sm">
          <div>
            <label className="text-xs text-slate-400">补能类型</label>
            <select
              value={form.charge_type}
              onChange={(e) => setForm({ ...form, charge_type: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
            >
              <option value="swap">蔚来换电</option>
              <option value="dc_fast">直流快充</option>
              <option value="ac_slow">交流家充/慢充</option>
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-400">站点名称</label>
            <input
              value={form.location_name}
              onChange={(e) => setForm({ ...form, location_name: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
            />
          </div>
          <div className="grid grid-cols-2 gap-2">
            <div>
              <label className="text-xs text-slate-400">起始 SOC%</label>
              <input
                type="number"
                value={form.start_soc}
                onChange={(e) => setForm({ ...form, start_soc: Number(e.target.value) })}
                className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
              />
            </div>
            <div>
              <label className="text-xs text-slate-400">结束 SOC%</label>
              <input
                type="number"
                value={form.end_soc}
                onChange={(e) => setForm({ ...form, end_soc: Number(e.target.value) })}
                className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
              />
            </div>
          </div>
          <div>
            <label className="text-xs text-slate-400">补能度数 (kWh)</label>
            <input
              type="number"
              step="0.1"
              value={form.energy_added_kwh}
              onChange={(e) => setForm({ ...form, energy_added_kwh: Number(e.target.value) })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">费用 (元)</label>
            <input
              type="number"
              step="0.01"
              value={form.cost_cny}
              onChange={(e) => setForm({ ...form, cost_cny: Number(e.target.value) })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
            />
          </div>
          <div className="flex items-end gap-2">
            <button type="submit" className="px-4 py-2 rounded-xl bg-[#D4FF00] text-black font-semibold text-sm">
              保存记录
            </button>
            <button type="button" onClick={() => setShowAdd(false)} className="px-4 py-2 rounded-xl bg-slate-800 text-slate-300 text-sm">
              取消
            </button>
          </div>
        </form>
      )}

      {/* List & Power Curve / Order Detail */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
        <div className="lg:col-span-6 space-y-2.5">
          {items.length === 0 ? (
            <div className="card-glass p-6 text-center text-slate-400 text-sm">
              暂无充电或换电记录。插枪充电或换电时状态机会自动记录，也可点击右上角「导入官方订单」或「手动补录」。
            </div>
          ) : (
            items.map((c) => {
              const badge = TYPE_LABEL[c.charge_type] || TYPE_LABEL.ac_slow
              return (
                <div
                  key={c.id}
                  onClick={() => selectSession(c)}
                  className={`card-glass p-4 cursor-pointer transition ${
                    selected?.id === c.id ? 'border-[#D4FF00] bg-[#171E27]' : 'hover:border-slate-700'
                  }`}
                >
                  <div className="flex items-center justify-between gap-2 mb-1.5">
                    <div className="flex items-center gap-2 min-w-0">
                      <span className={`px-2 py-0.5 rounded-md text-xs font-medium shrink-0 ${badge.cls}`}>{badge.text}</span>
                      <span className="text-sm font-semibold text-white truncate">{c.location_name}</span>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        handleDelete(c.id)
                      }}
                      className="text-slate-500 hover:text-rose-400 p-1 shrink-0"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  <div className="text-xs text-slate-400 mb-2.5 flex flex-wrap items-center gap-2">
                    <span>{c.started_at.replace('T', ' ')}</span>
                    {c.operator_name && (
                      <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 text-[11px]">{c.operator_name}</span>
                    )}
                    {c.external_order_id && (
                      <span className="px-1.5 py-0.5 rounded bg-[#D4FF00]/10 text-[#D4FF00] text-[11px]">官方订单</span>
                    )}
                  </div>
                  <div className="grid grid-cols-4 gap-2 text-xs pt-2 border-t border-slate-800/80">
                    <div>
                      <div className="text-slate-400">电量 / 方式</div>
                      <div className="text-white font-semibold truncate">{formatSoc(c)}</div>
                    </div>
                    <div>
                      <div className="text-slate-400">充入</div>
                      <div className="text-[#D4FF00] font-semibold">+{c.energy_added_kwh.toFixed(2)} kWh</div>
                    </div>
                    <div>
                      <div className="text-slate-400">耗时</div>
                      <div className="text-white font-semibold">{Math.round(c.duration_min)} min</div>
                    </div>
                    <div className="text-right">
                      <div className="text-slate-400">费用</div>
                      <div className="text-white font-semibold">¥{c.cost_cny.toFixed(2)}</div>
                    </div>
                  </div>
                </div>
              )
            })
          )}
        </div>

        <div className="lg:col-span-6">
          <div className="card-glass p-5 h-full space-y-4">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm font-semibold text-white flex items-center gap-1.5 truncate">
                {selected?.charge_type === 'swap' ? (
                  <RefreshCw className="w-4 h-4 text-emerald-400 shrink-0" />
                ) : (
                  <Zap className="w-4 h-4 text-sky-400 shrink-0" />
                )}
                {selected ? `${selected.location_name}` : '补能功率与 SOC 曲线'}
              </span>
              {selected && (
                <span className="text-xs text-slate-400 shrink-0">
                  {selected.max_power_kw > 0 ? `均/峰 ${selected.avg_power_kw.toFixed(1)} kW` : '等待采集功率'}
                </span>
              )}
            </div>

            {selected && (selected.external_order_id || selected.electricity_price != null || selected.spot_name) && (
              <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3.5 space-y-2.5 text-xs">
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                  <div>
                    <div className="text-slate-400">实付总额</div>
                    <div className="text-lg font-bold text-white mt-0.5">¥{selected.cost_cny.toFixed(2)}</div>
                  </div>
                  <div>
                    <div className="text-slate-400">电费 / 服务费</div>
                    <div className="text-sm font-semibold text-slate-200 mt-1">
                      ¥{selected.electricity_price?.toFixed(2) ?? '--'} / ¥{selected.service_price?.toFixed(2) ?? '--'}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-400">综合单价</div>
                    <div className="text-sm font-semibold text-[#D4FF00] mt-1">
                      ¥{selected.price_per_kwh.toFixed(2)}/kWh
                    </div>
                  </div>
                </div>
                <div className="pt-2 border-t border-slate-800/80 space-y-1 text-slate-300">
                  {selected.spot_name && <div>桩位：{selected.spot_name}</div>}
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-slate-400">
                    {selected.operator_name && <span>运营商：{selected.operator_name}</span>}
                    {selected.charge_model && <span>方式：{selected.charge_model}</span>}
                    {selected.avg_power_kw > 0 && <span>平均功率：{selected.avg_power_kw.toFixed(1)} kW</span>}
                  </div>
                  {selected.external_order_id && (
                    <div className="text-[11px] text-slate-500 font-mono">订单号：{selected.external_order_id}</div>
                  )}
                </div>
              </div>
            )}

            {points.length > 1 ? (
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={points.map((p) => ({ ...p, time: p.timestamp.slice(11, 16) }))}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1F2937" />
                    <XAxis dataKey="time" stroke="#64748B" fontSize={11} />
                    <YAxis stroke="#64748B" fontSize={11} />
                    <Tooltip contentStyle={{ backgroundColor: '#0E1217', borderColor: '#334155', fontSize: 12 }} />
                    <Area type="monotone" dataKey="power_kw" name="功率 (kW)" stroke="#38BDF8" fill="#38BDF8" fillOpacity={0.2} />
                    <Area type="monotone" dataKey="soc" name="SOC (%)" stroke="#D4FF00" fill="#D4FF00" fillOpacity={0.12} />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="h-48 flex flex-col items-center justify-center text-slate-400 text-sm gap-2">
                <BatteryCharging className="w-8 h-8 text-slate-600" />
                <span className="text-center text-xs">
                  {selected?.charge_type === 'swap'
                    ? '换电事件无连续功率曲线（约 3-5 分钟极速满电）'
                    : selected?.external_order_id
                    ? '该条为官方历史订单导入，无逐秒功率曲线；后续实时充电时将自动记录曲线'
                    : '实时采集充电过程时将自动绘制功率与 SOC 曲线'}
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
