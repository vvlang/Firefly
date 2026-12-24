import React, { useEffect, useState } from 'react'
import {
  Bell,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  MapPin,
  Plus,
  Plug,
  Save,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
} from 'lucide-react'
import { api } from '../api/client'
import { Geofence } from '../types'

interface Props {
  onUpdated: () => Promise<void>
}

export const Settings: React.FC<Props> = ({ onUpdated }) => {
  const [adapterForm, setAdapterForm] = useState<any>({
    active_adapter: 'firefly_app',
    poll_interval_active_sec: 12,
    poll_interval_idle_sec: 180,
    vehicle_name: '我的萤火虫 firefly',
    battery_capacity_kwh: 42.1,
    cltc_range_km: 420,
    firefly_config: { status_url: '', journey_url: '', authorization: '', user_agent: '' },
    webhook_token: '',
  })
  const [notifyForm, setNotifyForm] = useState<any>({
    enabled: false,
    bark_url: '',
    wecom_webhook: '',
    serverchan_key: '',
    custom_webhook_url: '',
    notify_charge_complete: true,
    notify_swap_complete: true,
    notify_low_soc: true,
    low_soc_threshold: 20,
    notify_vampire_drain: true,
    vampire_drain_threshold_pct: 3.0,
    notify_trip_summary: false,
    notify_token_expired: true,
  })
  const [fences, setFences] = useState<Geofence[]>([])
  const [newFence, setNewFence] = useState({
    name: '',
    latitude: 31.2304,
    longitude: 121.4737,
    radius_m: 250,
    price_per_kwh: 0.65,
    category: 'home',
  })
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [testResult, setTestResult] = useState<string | null>(null)
  const [captureText, setCaptureText] = useState('')
  const [parsing, setParsing] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)

  const stashOverrideUrl = `${window.location.origin}/api/v1/settings/stash.stoverride`
  const isConfigured = !!(adapterForm.firefly_config?.status_url && adapterForm.firefly_config?.authorization)

  const load = async () => {
    const res = await api.getSettings()
    const s = res.settings || {}
    setAdapterForm({
      active_adapter: s.active_adapter || 'firefly_app',
      poll_interval_active_sec: s.poll_interval_active_sec ?? 12,
      poll_interval_idle_sec: s.poll_interval_idle_sec ?? 180,
      vehicle_name: s.vehicle_name || '我的萤火虫 firefly',
      battery_capacity_kwh: s.battery_capacity_kwh ?? 42.1,
      cltc_range_km: s.cltc_range_km ?? 420,
      firefly_config: {
        status_url: '',
        journey_url: '',
        authorization: '',
        user_agent: 'app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1',
        ...(s.firefly_config || {}),
      },
      webhook_token: s.webhook_token || '',
    })
    if (s.notify_config) setNotifyForm(s.notify_config)
    setFences(res.geofences || [])
  }

  useEffect(() => {
    load()
  }, [])

  const handleParseCapture = async () => {
    if (!captureText.trim()) return
    setParsing(true)
    setTestResult('正在自动识别并验证真车连通性...')
    try {
      const res = await api.parseCapture(captureText)
      if (res.ok) {
        setTestResult(
          `✅ 连接成功！当前电量 ${res.telemetry.soc}% · 总里程 ${res.telemetry.odometer_km} km${
            res.journey_auto_derived ? ' · 已自动开通历史行程一键同步' : ''
          }`
        )
        setCaptureText('')
        await load()
        await onUpdated()
      } else {
        setTestResult(`❌ 识别失败：${res.error}`)
      }
    } finally {
      setParsing(false)
    }
  }

  const copyText = (txt: string, tip: string) => {
    navigator.clipboard?.writeText(txt)
    setStatusMsg(tip)
  }

  const saveAdapter = async () => {
    await api.saveAdapter(adapterForm)
    setStatusMsg('车辆与高级配置已保存！')
    await onUpdated()
  }

  const testAdapter = async () => {
    setTestResult('正在测试连接...')
    const res = await api.testAdapter(adapterForm)
    if (res.ok && res.telemetry) {
      setTestResult(
        `✅ 连通正常！SOC ${res.telemetry.soc}% · CLTC ${res.telemetry.est_range_km} km · 总里程 ${res.telemetry.odometer_km} km`
      )
    } else if (res.ok) {
      setTestResult(`✅ ${res.message}`)
    } else {
      setTestResult(`❌ 测试失败：${res.error}`)
    }
  }

  const saveNotify = async () => {
    await api.saveNotifications(notifyForm)
    setStatusMsg('通知推送配置已保存！')
  }

  const testNotify = async () => {
    await api.saveNotifications(notifyForm)
    const res = await api.testNotification()
    setStatusMsg(res.sent ? `✅ 测试推送已发送至：${res.channels.join(', ')}` : `⚠️ 未发送：${res.reason || res.errors?.join('; ')}`)
  }

  const addFence = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!newFence.name.trim()) return
    await api.createGeofence(newFence)
    setNewFence({ ...newFence, name: '' })
    load()
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-white">系统设置</h1>
        <p className="text-xs text-slate-400 mt-1">只需 1 分钟连接你的蔚来萤火虫，全程只读查询、不写入不控车</p>
      </div>

      {statusMsg && (
        <div className="card-glass border-emerald-500/40 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200 flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0" />
          {statusMsg}
        </div>
      )}

      {/* 1. 极简车辆连接区 */}
      <div className="card-glass p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Plug className="w-4 h-4 text-[#D4FF00]" />
            <h2 className="text-base font-semibold text-white">连接我的萤火虫</h2>
            <span
              className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                isConfigured ? 'bg-emerald-500/20 text-emerald-300' : 'bg-amber-500/20 text-amber-300'
              }`}
            >
              {isConfigured ? '已绑定真车凭据' : '待绑定'}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1 text-[11px] text-emerald-300 bg-emerald-500/10 border border-emerald-500/25 px-2.5 py-1 rounded-lg">
              <ShieldCheck className="w-3.5 h-3.5" />
              严格只读 · 零控车权限
            </span>
            {isConfigured && (
              <button onClick={testAdapter} className="px-3 py-1.5 rounded-xl bg-slate-800 text-slate-200 text-xs hover:bg-slate-700">
                验证连接
              </button>
            )}
          </div>
        </div>

        {/* 爱车名称 */}
        <div className="flex flex-col sm:flex-row sm:items-end gap-3">
          <div className="flex-1">
            <label className="text-xs text-slate-400">爱车昵称</label>
            <input
              value={adapterForm.vehicle_name}
              onChange={(e) => setAdapterForm({ ...adapterForm, vehicle_name: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-sm text-white"
            />
          </div>
          <button
            onClick={saveAdapter}
            className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-medium shrink-0"
          >
            <Save className="w-3.5 h-3.5" />
            保存昵称
          </button>
        </div>

        {testResult && (
          <div className="text-xs px-3.5 py-2.5 rounded-xl bg-slate-900 border border-slate-700 text-slate-200">{testResult}</div>
        )}

        {/* 方式一：一键粘贴 Stream / cURL（所有车友通用） */}
        <div className="rounded-2xl bg-slate-900/70 border border-slate-800 p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="text-sm font-semibold text-white">方式一：一键粘贴抓包文本（通用 · 最简单）</div>
              <div className="text-xs text-slate-400 mt-0.5">
                用 iPhone 免费工具 Stream 抓一次 firefly App 下拉刷新，把包含 <code className="text-slate-300">/status</code> 的整段抓包文本直接粘进来即可，历史行程接口将自动推导。
              </div>
            </div>
            <button
              onClick={handleParseCapture}
              disabled={parsing || !captureText.trim()}
              className="px-4 py-2 rounded-xl bg-[#D4FF00] text-black text-xs font-semibold hover:brightness-95 disabled:opacity-50 shrink-0"
            >
              {parsing ? '识别连接中...' : '一键识别并连接'}
            </button>
          </div>
          <textarea
            rows={4}
            value={captureText}
            onChange={(e) => setCaptureText(e.target.value)}
            placeholder="在此粘贴 Stream 抓包全文或 cURL 命令（无需手动拆分 URL 和 Token）..."
            className="w-full bg-slate-950/90 border border-slate-700/80 rounded-xl px-3 py-2.5 text-xs text-slate-200 font-mono focus:border-[#D4FF00] outline-none"
          />
        </div>

        {/* 方式二：Stash 无感自动续期 */}
        <div className="rounded-2xl bg-[#D4FF00]/5 border border-[#D4FF00]/25 p-4 space-y-2.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-sm font-semibold text-[#D4FF00] flex items-center gap-1.5">
              <Sparkles className="w-4 h-4" />
              方式二：iOS Stash 无感自动续期（打开 App 即自动同步）
            </div>
            <button
              onClick={() =>
                copyText(stashOverrideUrl, '已复制 Stash 覆写链接！打开 Stash → 覆写 → 从 URL 下载 并粘贴启用即可。')
              }
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-[#D4FF00] text-black text-xs font-semibold hover:brightness-95"
            >
              <Copy className="w-3.5 h-3.5" />
              复制覆写链接
            </button>
          </div>
          <div className="text-xs text-slate-300 font-mono break-all bg-slate-950/70 px-3 py-2 rounded-xl">
            {stashOverrideUrl}
          </div>
          <p className="text-xs text-slate-400">
            在 Stash 开启 MITM 并从上方 URL 导入覆写后，仅针对 <code className="text-slate-300">icar.firefly.com.cn</code> 单域名只读捕获，平时打开一下 firefly App 就会自动同步最新凭据，无需手动续期。
          </p>
        </div>

        {/* 折叠的高级配置（默认隐藏复杂 URL 与技术参数） */}
        <div className="pt-1">
          <button
            onClick={() => setShowAdvanced((v) => !v)}
            className="inline-flex items-center gap-1.5 text-xs text-slate-400 hover:text-slate-200 transition"
          >
            {showAdvanced ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
            {showAdvanced ? '收起高级配置' : '展开高级配置（采集模式、轮询频率、手动编辑 URL）'}
          </button>

          {showAdvanced && (
            <div className="mt-3 pt-4 border-t border-slate-800 space-y-3 text-sm">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="text-xs text-slate-400">采集模式</label>
                  <select
                    value={adapterForm.active_adapter}
                    onChange={(e) => setAdapterForm({ ...adapterForm, active_adapter: e.target.value })}
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                  >
                    <option value="firefly_app">萤火虫真车 App（只读）</option>
                    <option value="simulator">内置模拟器（体验演示）</option>
                    <option value="webhook">Webhook 被动上报</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs text-slate-400">行车/充电轮询间隔 (秒)</label>
                  <input
                    type="number"
                    value={adapterForm.poll_interval_active_sec}
                    onChange={(e) => setAdapterForm({ ...adapterForm, poll_interval_active_sec: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400">驻车休眠轮询间隔 (秒)</label>
                  <input
                    type="number"
                    value={adapterForm.poll_interval_idle_sec}
                    onChange={(e) => setAdapterForm({ ...adapterForm, poll_interval_idle_sec: Number(e.target.value) })}
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
                  />
                </div>
              </div>

              <div>
                <label className="text-xs text-slate-400">实时状态接口 URL（自动填充）</label>
                <textarea
                  rows={2}
                  value={adapterForm.firefly_config.status_url}
                  onChange={(e) =>
                    setAdapterForm({
                      ...adapterForm,
                      firefly_config: { ...adapterForm.firefly_config, status_url: e.target.value },
                    })
                  }
                  className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-300 font-mono"
                />
              </div>
              <div>
                <label className="text-xs text-slate-400">历史行程网关 URL（自动推导）</label>
                <input
                  value={adapterForm.firefly_config.journey_url}
                  onChange={(e) =>
                    setAdapterForm({
                      ...adapterForm,
                      firefly_config: { ...adapterForm.firefly_config, journey_url: e.target.value },
                    })
                  }
                  className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-300 font-mono"
                />
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label className="text-xs text-slate-400">Authorization (Bearer Token)</label>
                  <input
                    type="password"
                    value={adapterForm.firefly_config.authorization}
                    onChange={(e) =>
                      setAdapterForm({
                        ...adapterForm,
                        firefly_config: { ...adapterForm.firefly_config, authorization: e.target.value },
                      })
                    }
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-300 font-mono"
                  />
                </div>
                <div>
                  <label className="text-xs text-slate-400">同步安全密钥 (Stash / Webhook)</label>
                  <input
                    value={adapterForm.webhook_token}
                    onChange={(e) => setAdapterForm({ ...adapterForm, webhook_token: e.target.value })}
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-300 font-mono"
                  />
                </div>
              </div>
              <div className="flex justify-end">
                <button
                  onClick={saveAdapter}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs"
                >
                  <Save className="w-3.5 h-3.5" />
                  保存高级配置
                </button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 2. Notifications */}
      <div className="card-glass p-5 space-y-4">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <Bell className="w-4 h-4 text-sky-400" />
            消息推送与告警（Bark / 企业微信 / Server酱 / Webhook）
          </h2>
          <div className="flex items-center gap-2">
            <button onClick={testNotify} className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-800 text-slate-200 text-xs hover:bg-slate-700">
              <Send className="w-3.5 h-3.5" />
              发送测试
            </button>
            <button onClick={saveNotify} className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs">
              <Save className="w-3.5 h-3.5" />
              保存推送
            </button>
          </div>
        </div>

        <label className="inline-flex items-center gap-2 text-sm text-slate-200 cursor-pointer">
          <input
            type="checkbox"
            checked={notifyForm.enabled}
            onChange={(e) => setNotifyForm({ ...notifyForm, enabled: e.target.checked })}
            className="accent-[#D4FF00]"
          />
          启用推送通知
        </label>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
          <div>
            <label className="text-xs text-slate-400">Bark 推送地址 (iOS)</label>
            <input
              value={notifyForm.bark_url}
              onChange={(e) => setNotifyForm({ ...notifyForm, bark_url: e.target.value })}
              placeholder="https://api.day.app/YOUR_KEY"
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">企业微信机器人 Webhook</label>
            <input
              value={notifyForm.wecom_webhook}
              onChange={(e) => setNotifyForm({ ...notifyForm, wecom_webhook: e.target.value })}
              placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..."
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">Server酱 SendKey (微信)</label>
            <input
              value={notifyForm.serverchan_key}
              onChange={(e) => setNotifyForm({ ...notifyForm, serverchan_key: e.target.value })}
              placeholder="SCT..."
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">自定义 Webhook URL（飞牛/飞书/Gotify/HA）</label>
            <input
              value={notifyForm.custom_webhook_url}
              onChange={(e) => setNotifyForm({ ...notifyForm, custom_webhook_url: e.target.value })}
              placeholder="https://..."
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
        </div>

        <div className="flex flex-wrap gap-4 text-xs text-slate-300 pt-2">
          {[
            ['notify_charge_complete', '充电完成通知'],
            ['notify_swap_complete', '换电完成通知'],
            ['notify_low_soc', `低电量告警 (<${notifyForm.low_soc_threshold}%)`],
            ['notify_vampire_drain', `异常停放掉电 (>${notifyForm.vampire_drain_threshold_pct}%)`],
            ['notify_token_expired', 'Token 过期提醒'],
            ['notify_trip_summary', '单次行程结束简报'],
          ].map(([key, label]) => (
            <label key={key} className="inline-flex items-center gap-1.5 cursor-pointer">
              <input
                type="checkbox"
                checked={!!notifyForm[key]}
                onChange={(e) => setNotifyForm({ ...notifyForm, [key]: e.target.checked })}
                className="accent-[#D4FF00]"
              />
              {label}
            </label>
          ))}
        </div>
      </div>

      {/* 3. Geofences */}
      <div className="card-glass p-5 space-y-4">
        <h2 className="text-base font-semibold text-white flex items-center gap-2">
          <MapPin className="w-4 h-4 text-emerald-400" />
          常用地点地理围栏与电价
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {fences.map((f) => (
            <div key={f.id} className="bg-slate-900/70 border border-slate-800 rounded-xl p-3 flex items-start justify-between">
              <div className="text-xs space-y-1">
                <div className="text-sm font-semibold text-white">{f.name}</div>
                <div className="text-slate-400">
                  {f.latitude.toFixed(4)}, {f.longitude.toFixed(4)} · 半径 {f.radius_m}m
                </div>
                <div className="text-[#D4FF00]">电价 ¥{f.price_per_kwh}/kWh</div>
              </div>
              <button onClick={() => api.deleteGeofence(f.id).then(load)} className="text-slate-500 hover:text-rose-400 p-1">
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </div>
          ))}
        </div>

        <form onSubmit={addFence} className="grid grid-cols-2 sm:grid-cols-6 gap-2 pt-2 text-xs">
          <input
            placeholder="地点名称（如：家充）"
            value={newFence.name}
            onChange={(e) => setNewFence({ ...newFence, name: e.target.value })}
            className="col-span-2 bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
          />
          <input
            type="number"
            step="0.0001"
            placeholder="纬度"
            value={newFence.latitude}
            onChange={(e) => setNewFence({ ...newFence, latitude: Number(e.target.value) })}
            className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
          />
          <input
            type="number"
            step="0.0001"
            placeholder="经度"
            value={newFence.longitude}
            onChange={(e) => setNewFence({ ...newFence, longitude: Number(e.target.value) })}
            className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
          />
          <input
            type="number"
            step="0.01"
            placeholder="电价 元/度"
            value={newFence.price_per_kwh}
            onChange={(e) => setNewFence({ ...newFence, price_per_kwh: Number(e.target.value) })}
            className="bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-white"
          />
          <button type="submit" className="inline-flex items-center justify-center gap-1 rounded-xl bg-slate-800 hover:bg-slate-700 text-[#D4FF00] font-medium">
            <Plus className="w-3.5 h-3.5" /> 添加围栏
          </button>
        </form>
      </div>
    </div>
  )
}
