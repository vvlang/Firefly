import React, { useEffect, useState } from 'react'
import { BatteryCharging, CheckCircle2, FileDown, MapPin, Plus, RefreshCw, Save, Trash2, X, Zap } from 'lucide-react'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api } from '../api/client'
import { ChargePoint, ChargeSession, Geofence } from '../types'

const TYPE_LABEL: Record<string, { text: string; cls: string }> = {
  dc_fast: { text: '直流快充', cls: 'bg-sky-500/20 text-sky-300' },
  ac_slow: { text: '交流家充/慢充', cls: 'bg-indigo-500/20 text-indigo-300' },
  swap: { text: '蔚来换电', cls: 'bg-emerald-500/20 text-emerald-300' },
}

const ACTION_LABEL: Record<string, string> = {
  created: '新增',
  merged: '融合',
  updated: '更新',
  skipped: '已存在',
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
  const [importRows, setImportRows] = useState<any[]>([])
  const [importPending, setImportPending] = useState<any[]>([])
  const [stashStatus, setStashStatus] = useState<any>(null)
  const [fences, setFences] = useState<Geofence[]>([])
  const [showFenceBox, setShowFenceBox] = useState(false)
  const [fenceSaving, setFenceSaving] = useState(false)
  const [fenceMsg, setFenceMsg] = useState<string | null>(null)
  const [matchedFence, setMatchedFence] = useState<Geofence | null>(null)
  const [applyToCurrent, setApplyToCurrent] = useState(true)
  const [fenceForm, setFenceForm] = useState<{
    name: string
    latitude: number
    longitude: number
    radius_m: number
    price_per_kwh: number
    category: Geofence['category']
  }>({
    name: '',
    latitude: 0,
    longitude: 0,
    radius_m: 250,
    price_per_kwh: 0.65,
    category: 'charger',
  })

  const refreshFences = async () => {
    try {
      const res = await api.getSettings()
      setFences(res.geofences || [])
    } catch {
      /* 忽略 */
    }
  }

  const approxDistM = (lat1: number, lng1: number, lat2: number, lng2: number) => {
    const dLat = (lat1 - lat2) * 111000
    const dLng = (lng1 - lng2) * 111000 * Math.cos(((lat1 + lat2) * Math.PI) / 360)
    return Math.hypot(dLat, dLng)
  }

  const openFenceBox = (s: ChargeSession) => {
    const near = fences.find((f) => approxDistM(f.latitude, f.longitude, s.latitude, s.longitude) <= Math.max(f.radius_m, 250)) || null
    setMatchedFence(near)
    setFenceMsg(null)
    setApplyToCurrent(s.data_source !== 'official')
    const defaultCat: Geofence['category'] =
      s.charge_type === 'swap' ? 'swap_station' : s.charge_type === 'ac_slow' ? 'home' : 'charger'
    setFenceForm({
      name: near?.name || s.location_name || s.spot_name || '常用充电站',
      latitude: Number(s.latitude.toFixed(6)),
      longitude: Number(s.longitude.toFixed(6)),
      radius_m: near?.radius_m || 250,
      price_per_kwh:
        s.price_per_kwh > 0
          ? Number(s.price_per_kwh.toFixed(2))
          : near?.price_per_kwh ?? 0.65,
      category: near?.category || defaultCat,
    })
    setShowFenceBox(true)
  }

  const handleSaveStationFence = async (mode: 'create' | 'update') => {
    if (!selected || !fenceForm.name.trim()) return
    setFenceSaving(true)
    setFenceMsg(null)
    try {
      if (mode === 'update' && matchedFence) {
        await api.updateGeofence(matchedFence.id, fenceForm)
      } else {
        await api.createGeofence(fenceForm)
      }
      if (applyToCurrent && selected.data_source !== 'official' && selected.energy_added_kwh > 0) {
        const newCost = Number((selected.energy_added_kwh * fenceForm.price_per_kwh).toFixed(2))
        await api.updateCharge(selected.id, {
          location_name: fenceForm.name.trim(),
          cost_cny: newCost,
        })
      }
      await refreshFences()
      await load(filter, selected.id)
      setFenceMsg(
        mode === 'update'
          ? `✅ 已更新常用充电站「${fenceForm.name}」电价为 ¥${fenceForm.price_per_kwh}/kWh`
          : `✅ 已将「${fenceForm.name}」加入常用地点围栏（¥${fenceForm.price_per_kwh}/kWh），下次在此充电将自动套用！`
      )
      setShowFenceBox(false)
    } catch (e: any) {
      setFenceMsg(`❌ 保存失败：${e?.message || e}`)
    } finally {
      setFenceSaving(false)
    }
  }

  const refreshStashStatus = async () => {
    try {
      setStashStatus(await api.getStashStatus())
    } catch {
      /* 忽略 */
    }
  }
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
    setShowFenceBox(false)
    setFenceMsg(null)
    const detail = await api.getChargeDetail(s.id)
    setPoints(detail.points || [])
  }

  const handleImport = async () => {
    setImporting(true)
    setImportMsg(null)
    setImportRows([])
    setImportPending([])
    try {
      const res = await api.syncAllCharges()
      if (res.ok && res.summary) {
        const sm = res.summary
        const failNote = sm.failed ? `，失败 ${sm.failed} 笔` : ''
        const pendNote = sm.pending ? `，待补详情 ${sm.pending} 笔` : ''
        setImportRows(res.results || [])
        setImportPending(res.pending || [])
        setImportMsg(
          `✅ 自动同步完成：共 ${sm.total} 笔，新增 ${sm.created} / 更新 ${sm.updated} / 融合 ${sm.merged}${failNote}${pendNote} · 合计 ${sm.energy_kwh} kWh · ¥${Number(sm.cost_cny).toFixed(2)}`
        )
        await load(filter)
      } else {
        setImportMsg(`❌ 同步失败：${res.error}`)
      }
    } catch (e: any) {
      setImportMsg(`❌ 同步失败：${e.message}`)
    } finally {
      setImporting(false)
    }
  }

  const handleBatchImport = async () => {
    if (!importText.trim()) return
    setImporting(true)
    setImportMsg(null)
    setImportRows([])
    setImportPending([])
    try {
      const res = await api.importChargeCapture(importText)
      if (res.ok && res.summary) {
        const sm = res.summary
        const failNote = sm.failed ? `，失败 ${sm.failed} 笔` : ''
        const pendNote = sm.pending ? `，待补详情 ${sm.pending} 笔` : ''
        setImportRows(res.results || [])
        setImportPending(res.pending || [])
        setImportMsg(
          `✅ 批量导入完成：共 ${sm.total} 笔，新增 ${sm.created} / 更新 ${sm.updated} / 融合 ${sm.merged} / 跳过 ${sm.skipped}${failNote}${pendNote} · 合计 ${sm.energy_kwh} kWh · ¥${Number(sm.cost_cny).toFixed(2)}`
        )
        setImportText('')
        await load(filter)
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
    refreshStashStatus()
    refreshFences()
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
          <p className="text-xs text-slate-400 mt-1">支持自动识别快充/家充/换电，一键导入全部 firefly 官方充电订单（含电费与服务费拆解），并可由车况抓包还原最近一次充电时段</p>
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
            导入充电信息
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

      {/* Import Official Charge Orders Panel */}
      {showImport && (
        <div className="card-glass p-4 space-y-3 border-[#D4FF00]/30">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-white">一键导入所有充电信息</div>
              <div className="text-xs text-slate-400 mt-0.5">
                可一次粘贴多段抓包（单笔订单详情 / 订单列表响应 / 车况 status），系统会递归找出其中
                <strong className="text-slate-300"> 全部 </strong>
                订单逐笔幂等入账；车况抓包还能还原「最近一次充电时段」。官方接口对完整 URL 签名，服务端无法自行翻页，
                想要全量请在手机 App 翻页后由 Stash 自动推送，或把多段抓包合并粘贴。
              </div>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={() => setShowImport(false)}
                className="px-3 py-1.5 rounded-xl bg-slate-800 text-slate-300 text-xs"
              >
                取消
              </button>
              <button
                onClick={handleImport}
                disabled={importing}
                title="原样重放系统设置里已保存的官方订单地址（仅抓到过的那几页）"
                className="px-3 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium disabled:opacity-50"
              >
                {importing ? '同步中...' : '自动同步已保存地址'}
              </button>
              <button
                onClick={handleBatchImport}
                disabled={importing || !importText.trim()}
                className="px-4 py-1.5 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs disabled:opacity-50"
              >
                {importing ? '导入中...' : '一键导入全部'}
              </button>
            </div>
          </div>
          <textarea
            rows={4}
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            placeholder="在此粘贴包含 app.firefly.com.cn/cas/app/api/v1/charge/... 的 Stream 抓包全文或响应 JSON（可多段直接拼接）；也可粘贴 icar.firefly.com.cn 车况抓包以还原最近一次充电时段..."
            className="w-full bg-slate-950/90 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-200 font-mono focus:border-[#D4FF00] outline-none"
          />
          {importRows.length > 0 && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/60 divide-y divide-slate-800/70 max-h-56 overflow-y-auto">
              {importRows.map((r, idx) => (
                <div key={`${r.order_id}-${idx}`} className="px-3 py-2 flex items-center gap-3 text-xs">
                  <span
                    className={`px-1.5 py-0.5 rounded text-[11px] shrink-0 ${
                      r.action === 'created'
                        ? 'bg-emerald-500/15 text-emerald-300'
                        : r.action === 'merged'
                        ? 'bg-sky-500/15 text-sky-300'
                        : r.action === 'updated'
                        ? 'bg-slate-700/60 text-slate-300'
                        : 'bg-amber-500/15 text-amber-300'
                    }`}
                  >
                    {ACTION_LABEL[r.action] || r.action}
                  </span>
                  <span className="text-slate-200 truncate flex-1 min-w-0">{r.location_name || '车端充电时段'}</span>
                  <span className="text-slate-500 font-mono shrink-0">{r.order_id || '—'}</span>
                  <span className="text-[#D4FF00] shrink-0 tabular-nums">
                    {r.energy_kwh != null ? `${Number(r.energy_kwh).toFixed(2)} kWh` : '—'}
                  </span>
                  <span className="text-white shrink-0 tabular-nums">
                    {r.cost_cny != null ? `¥${Number(r.cost_cny).toFixed(2)}` : '—'}
                  </span>
                </div>
              ))}
            </div>
          )}
          {importPending.length > 0 && (
            <div className="text-[11px] text-amber-300/90 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
              {importPending.length} 笔订单字段不全（官方接口签名覆盖 path，服务端无法拼接其它订单的详情地址）：
              {importPending.slice(0, 5).map((p) => p.order_id).join('、')}
              {importPending.length > 5 ? ' 等' : ''}。补一份该订单的详情抓包后再次导入即可补全。
            </div>
          )}

          {/* Stash 自动捕获（路线 A）：拿全量订单的唯一方式 */}
          <div className="rounded-xl border border-sky-500/25 bg-sky-500/[0.06] p-3.5 space-y-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs font-semibold text-sky-200 flex items-center gap-1.5">
                <Zap className="w-3.5 h-3.5" />
                Stash 自动捕获（拿全量订单）
              </div>
              <button
                onClick={refreshStashStatus}
                className="px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 text-[11px] hover:bg-slate-700"
              >
                刷新状态
              </button>
            </div>
            <div className="text-[11px] text-slate-300 leading-relaxed">
              官方接口对完整 URL 签名，服务端无法自己翻页。请在 Stash 启用 FireflyMate 覆写后，
              打开 firefly App 的<strong className="text-slate-200">充电记录列表并向下翻页</strong>——
              每一页的响应体都会自动推送到这台 NAS 并逐笔入账。翻过的页数就是抓到的订单数。
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
              <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-2.5 py-2">
                <div className="text-slate-500">已捕获订单</div>
                <div className="text-sky-300 font-semibold text-sm mt-0.5">
                  {stashStatus?.captured_orders ?? 0}
                </div>
              </div>
              <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-2.5 py-2">
                <div className="text-slate-500">捕获批次</div>
                <div className="text-sky-300 font-semibold text-sm mt-0.5">
                  {stashStatus?.captured_batches ?? 0}
                </div>
              </div>
              <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-2.5 py-2">
                <div className="text-slate-500">已登记地址</div>
                <div className="text-sky-300 font-semibold text-sm mt-0.5">
                  {(stashStatus?.detail_urls ?? 0) + (stashStatus?.list_urls ?? 0)}
                </div>
              </div>
              <div className="bg-slate-950/60 border border-slate-800 rounded-lg px-2.5 py-2">
                <div className="text-slate-500">最近捕获</div>
                <div className="text-sky-300 font-semibold text-sm mt-0.5">
                  {stashStatus?.last_captured_at ? stashStatus.last_captured_at.replace('T', ' ').slice(5) : '--'}
                </div>
              </div>
            </div>
            {(!stashStatus || !stashStatus.captured_orders) && (
              <div className="text-[11px] text-amber-300/90">
                还没有捕获到订单。若已装好覆写，请确认 Stash 已开启 MITM、覆写已启用，
                然后在 firefly App 里进入充电记录并下拉翻一页。
              </div>
            )}
          </div>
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
                    {!c.external_order_id && c.data_source === 'vehicle' && (
                      <span className="px-1.5 py-0.5 rounded bg-sky-500/15 text-sky-300 text-[11px]">车端实测</span>
                    )}
                    {!c.external_order_id && c.data_source === 'estimated' && (
                      <span className="px-1.5 py-0.5 rounded bg-amber-500/15 text-amber-300 text-[11px]">估算</span>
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

            {selected && (
              <div className="bg-slate-900/70 border border-slate-800 rounded-xl p-3.5 space-y-2.5 text-xs">
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                  <div>
                    <div className="text-slate-400">
                      {selected.data_source === 'official' ? '实付总额' : '估算费用'}
                    </div>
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
                  {!selected.external_order_id && (
                    <div className="text-[11px] text-amber-300/85">
                      非官方订单：度数为车端实测，费用按围栏单价估算（实际以充电桩账单为准）。
                    </div>
                  )}
                </div>

                {/* 一键将本次充电地点保存为常用充电站围栏与电价 */}
                {Math.abs(selected.latitude) > 0.01 && Math.abs(selected.longitude) > 0.01 && (
                  <div className="pt-2 border-t border-slate-800/80 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-[11px] text-slate-400">
                        坐标：{selected.latitude.toFixed(5)}, {selected.longitude.toFixed(5)}
                      </span>
                      <button
                        type="button"
                        onClick={() => (showFenceBox ? setShowFenceBox(false) : openFenceBox(selected))}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#D4FF00]/15 text-[#D4FF00] hover:bg-[#D4FF00]/25 text-xs font-medium transition"
                      >
                        <MapPin className="w-3.5 h-3.5" />
                        {showFenceBox ? '收起' : '设为常用充电站 / 电价'}
                      </button>
                    </div>

                    {fenceMsg && (
                      <div className="text-[11px] text-emerald-300 bg-emerald-500/10 border border-emerald-500/30 rounded-lg px-2.5 py-1.5">
                        {fenceMsg}
                      </div>
                    )}

                    {showFenceBox && (
                      <div className="bg-slate-950/85 border border-[#D4FF00]/40 rounded-xl p-3 space-y-2.5">
                        <div className="flex items-center justify-between text-xs">
                          <span className="font-semibold text-white">
                            {matchedFence ? `附近已有围栏「${matchedFence.name}」` : '自动带入本次充电坐标，添加为常用充电站'}
                          </span>
                          <button
                            type="button"
                            onClick={() => setShowFenceBox(false)}
                            className="text-slate-400 hover:text-white"
                          >
                            <X className="w-3.5 h-3.5" />
                          </button>
                        </div>
                        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                          <label className="space-y-0.5 text-[11px] text-slate-400">
                            <span>站点名称</span>
                            <input
                              value={fenceForm.name}
                              onChange={(e) => setFenceForm({ ...fenceForm, name: e.target.value })}
                              placeholder="如：公司地库快充站"
                              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs"
                            />
                          </label>
                          <label className="space-y-0.5 text-[11px] text-slate-400">
                            <span>站点类型</span>
                            <select
                              value={fenceForm.category}
                              onChange={(e) =>
                                setFenceForm({ ...fenceForm, category: e.target.value as Geofence['category'] })
                              }
                              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs"
                            >
                              <option value="charger">充电站</option>
                              <option value="home">家充</option>
                              <option value="work">公司</option>
                              <option value="swap_station">换电站</option>
                              <option value="other">其他</option>
                            </select>
                          </label>
                          <label className="space-y-0.5 text-[11px] text-slate-400">
                            <span>电价 (元/度)</span>
                            <input
                              type="number"
                              step="0.01"
                              min="0"
                              value={fenceForm.price_per_kwh}
                              onChange={(e) => setFenceForm({ ...fenceForm, price_per_kwh: Number(e.target.value) })}
                              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs"
                            />
                          </label>
                          <label className="space-y-0.5 text-[11px] text-slate-400">
                            <span>围栏半径 (米)</span>
                            <input
                              type="number"
                              step="10"
                              min="30"
                              value={fenceForm.radius_m}
                              onChange={(e) => setFenceForm({ ...fenceForm, radius_m: Number(e.target.value) })}
                              className="w-full bg-slate-900 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs"
                            />
                          </label>
                        </div>

                        {selected.data_source !== 'official' && (
                          <label className="inline-flex items-center gap-1.5 text-[11px] text-slate-300 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={applyToCurrent}
                              onChange={(e) => setApplyToCurrent(e.target.checked)}
                              className="accent-[#D4FF00]"
                            />
                            同时用此名称和电价重算本次充电费用（预估 ¥
                            {(selected.energy_added_kwh * fenceForm.price_per_kwh).toFixed(2)}）
                          </label>
                        )}

                        <div className="flex flex-wrap items-center justify-end gap-2 pt-1">
                          {matchedFence && (
                            <button
                              type="button"
                              disabled={fenceSaving}
                              onClick={() => handleSaveStationFence('update')}
                              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#D4FF00] text-black font-semibold text-xs disabled:opacity-60"
                            >
                              <Save className="w-3.5 h-3.5" />
                              更新已有围栏
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={fenceSaving}
                            onClick={() => handleSaveStationFence('create')}
                            className={`inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-semibold disabled:opacity-60 ${
                              matchedFence
                                ? 'bg-slate-800 text-slate-200 hover:bg-slate-700'
                                : 'bg-[#D4FF00] text-black'
                            }`}
                          >
                            <Plus className="w-3.5 h-3.5" />
                            {matchedFence ? '另存为新围栏' : '保存为常用充电站'}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}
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
