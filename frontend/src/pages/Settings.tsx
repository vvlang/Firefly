import React, { useEffect, useState } from 'react'
import {
  BatteryCharging,
  Bell,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  KeyRound,
  MapPin,
  Pencil,
  Plus,
  Plug,
  Save,
  Send,
  ShieldCheck,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api, setAccessToken } from '../api/client'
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
    firefly_config: { status_url: '', journey_url: '', authorization: '', user_agent: '' },
    webhook_token: '',
  })
  const [batteryForm, setBatteryForm] = useState<any>({
    battery_pack: 'auto',
    battery_capacity_override_kwh: '',
    cltc_range_km: '',
  })
  const [batteryInfo, setBatteryInfo] = useState<any>(null)
  const [geocodeForm, setGeocodeForm] = useState<{
    provider: string
    amap_key: string
    tencent_key: string
    tencent_sk: string
  }>({
    provider: 'auto',
    amap_key: '',
    tencent_key: '',
    tencent_sk: '',
  })
  const [geocodeMsg, setGeocodeMsg] = useState<string | null>(null)
  const [geocodeTesting, setGeocodeTesting] = useState(false)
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
  const [editingFenceId, setEditingFenceId] = useState<number | null>(null)
  const [editFence, setEditFence] = useState<{
    name: string
    latitude: number
    longitude: number
    radius_m: number
    price_per_kwh: number
    category: Geofence['category']
  }>({
    name: '',
    latitude: 31.2304,
    longitude: 121.4737,
    radius_m: 250,
    price_per_kwh: 0.65,
    category: 'home',
  })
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
  const [hasAuthConfigured, setHasAuthConfigured] = useState(false)
  const [tokenConfigured, setTokenConfigured] = useState(false)
  const [currentToken, setCurrentToken] = useState<string>('')
  const [tokenMsg, setTokenMsg] = useState<string>('')

  const isConfigured = !!(adapterForm.firefly_config?.status_url && adapterForm.firefly_config?.authorization)
  // Stash 从手机拉取覆写文件时无法自定义请求头，令牌需随 URL 携带
  const stashOverrideUrl = currentToken
    ? `${window.location.origin}/api/v1/settings/stash.stoverride?token=${encodeURIComponent(currentToken)}`
    : `${window.location.origin}/api/v1/settings/stash.stoverride`

  const load = async () => {
    const res = await api.getSettings()
    const s = res.settings || {}
    setAdapterForm({
      active_adapter: s.active_adapter || 'firefly_app',
      poll_interval_active_sec: s.poll_interval_active_sec ?? 12,
      poll_interval_idle_sec: s.poll_interval_idle_sec ?? 180,
      vehicle_name: s.vehicle_name || '我的萤火虫 firefly',
      firefly_config: {
        status_url: '',
        journey_url: '',
        authorization: '',
        user_agent: 'app_uni/2.11.1 (com.nio.fy; build:254; iOS 27.3.0) Alamofire/5.9.1',
        ...(s.firefly_config || {}),
      },
      // 访问令牌只保留「是否已配置」，绝不把服务端返回的掩码放进表单：
      // 否则任何一次保存（包括只改昵称）都会把掩码回传，后端若不做识别就会把真令牌写坏
      webhook_token: '',
    })
    try {
      const bat = await api.getBattery()
      setBatteryInfo(bat)
      setBatteryForm({
        battery_pack: bat.battery_pack_user_set ? bat.battery_pack : 'auto',
        battery_capacity_override_kwh:
          bat.battery_capacity_override_kwh != null ? String(bat.battery_capacity_override_kwh) : '',
        cltc_range_km: '',
      })
    } catch {
      /* 电池接口不可用时不阻塞其它设置 */
    }
    // 服务端返回的是脱敏串；这里只记录「是否已配置」，不回填明文
    const auth = String((s.firefly_config || {}).authorization || '')
    setHasAuthConfigured(!!auth && auth.includes('*'))
    setTokenConfigured(!!s.webhook_token && String(s.webhook_token).includes('*'))
    if (s.notify_config) setNotifyForm(s.notify_config)
    if (s.geocode_config) {
      setGeocodeForm({
        provider: s.geocode_config.provider || 'auto',
        amap_key: s.geocode_config.amap_key || '',
        tencent_key: s.geocode_config.tencent_key || '',
        tencent_sk: s.geocode_config.tencent_sk || '',
      })
    }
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

  /** 保存用载荷：令牌输入框留空 = 不修改，因此不提交该字段（避免空值被当成「清空」）。 */
  const adapterPayload = () => {
    const { webhook_token, ...rest } = adapterForm
    const trimmed = String(webhook_token || '').trim()
    return trimmed ? { ...rest, webhook_token: trimmed } : rest
  }

  const saveAdapter = async () => {
    try {
      const payload = adapterPayload()
      await api.saveAdapter(payload)
      // 手动换了令牌：本地立即换成新值，否则下一次请求会带着旧令牌 401
      if ((payload as any).webhook_token) {
        setAccessToken((payload as any).webhook_token)
        setAdapterForm({ ...adapterForm, webhook_token: '' })
      }
      setStatusMsg('车辆与高级配置已保存！')
      await onUpdated()
    } catch (e: any) {
      setStatusMsg(`❌ 保存失败：${e?.message || e}`)
    }
  }

  const saveBattery = async () => {
    const overrideRaw = String(batteryForm.battery_capacity_override_kwh ?? '').trim()
    const body: any = { battery_pack: batteryForm.battery_pack }
    if (overrideRaw === '') {
      body.battery_capacity_override_kwh = null
    } else {
      const num = Number(overrideRaw)
      if (!Number.isFinite(num) || num < 10 || num > 150) {
        setStatusMsg('❌ 可用容量需在 10 ~ 150 kWh 之间')
        return
      }
      body.battery_capacity_override_kwh = num
    }
    const cltcRaw = String(batteryForm.cltc_range_km ?? '').trim()
    if (cltcRaw !== '') {
      const num = Number(cltcRaw)
      if (!Number.isFinite(num) || num < 100 || num > 1200) {
        setStatusMsg('❌ CLTC 续航需在 100 ~ 1200 km 之间')
        return
      }
      body.cltc_range_km = num
    }
    const res = await api.saveBattery(body)
    setBatteryInfo(res)
    setStatusMsg('电池设置已保存！')
    await onUpdated()
  }

  const saveGeocode = async () => {
    setGeocodeMsg(null)
    try {
      const res = await api.saveGeocode(geocodeForm)
      if (res.geocode_config) {
        setGeocodeForm({
          provider: res.geocode_config.provider || 'auto',
          amap_key: res.geocode_config.amap_key || '',
          tencent_key: res.geocode_config.tencent_key || '',
          tencent_sk: res.geocode_config.tencent_sk || '',
        })
      }
      setGeocodeMsg('✅ 地图逆地理编码配置已保存（内置 100m 网格缓存，同地点不重复扣配额）')
    } catch (e: any) {
      setGeocodeMsg(`❌ 保存失败：${e?.message || e}`)
    }
  }

  const testGeocode = async () => {
    setGeocodeTesting(true)
    setGeocodeMsg('正在测试逆地理编码连通性（上海人民广场坐标）...')
    try {
      const res = await api.testGeocode(geocodeForm)
      if (res.ok) {
        setGeocodeMsg(`✅ ${res.provider_label}解析成功：${res.address}`)
      } else {
        setGeocodeMsg(`❌ 解析失败：${res.error}`)
      }
    } catch (e: any) {
      setGeocodeMsg(`❌ 测试异常：${e?.message || e}`)
    } finally {
      setGeocodeTesting(false)
    }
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

  const handleRotateToken = async () => {
    if (!window.confirm('重新生成后，旧令牌立即失效，Stash 覆写链接与手机端配置需要同步更新。确定继续？')) return
    try {
      const res = await api.rotateAccessToken()
      const token = res.token || ''
      // 本地立即换成新令牌，否则接下来的请求仍带旧令牌会 401、页面被门禁页顶掉
      if (token) setAccessToken(token)
      setCurrentToken(token)
      setTokenMsg(res.message || '新令牌已生成。')
      await load()
    } catch (e: any) {
      setTokenMsg(`❌ 轮换失败：${e?.message || e}`)
    }
  }

  const handleShowToken = async () => {
    try {
      const res = await api.revealAccessToken()
      setCurrentToken(res.token || '')
      setTokenMsg('令牌已显示，请立即复制保存。出于安全考虑不会自动隐藏，请勿分享。')
    } catch (e: any) {
      setTokenMsg(`读取失败：${e.message}`)
    }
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
              onClick={async () => {
                try {
                  const res = await api.revealAccessToken()
                  const token = res.token || ''
                  const url = `${window.location.origin}/api/v1/settings/stash.stoverride?token=${encodeURIComponent(token)}`
                  await navigator.clipboard?.writeText(url)
                  setCurrentToken(token)
                  setTokenMsg('已复制带令牌的 Stash 覆写链接。令牌只存在于你的设备与 NAS 之间，请勿转发。')
                } catch (e: any) {
                  setTokenMsg(`获取令牌失败：${e.message}`)
                }
              }}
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
                    placeholder={hasAuthConfigured ? '已配置（留空或保持掩码即不改动）' : '粘贴抓包中的 Bearer Token'}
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
                  <label className="text-xs text-slate-400">访问令牌 / 同步密钥（同一令牌，Stash 与 Webhook 共用）</label>
                  <input
                    type="password"
                    value={adapterForm.webhook_token}
                    placeholder={
                      tokenConfigured
                        ? '已配置（留空 = 不修改；更换请用下方「重新生成令牌」）'
                        : '留空 = 不修改；可粘贴 ≥16 位随机串'
                    }
                    onChange={(e) => setAdapterForm({ ...adapterForm, webhook_token: e.target.value })}
                    className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-300 font-mono"
                  />
                  <div className="text-[11px] text-slate-500 mt-1">
                    令牌不能为空：清空会让所有接口 401（包括本页面）。如需更换，请使用「重新生成令牌」。
                  </div>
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

      {/* 2. 电池版本与容量 */}
      <div className="card-glass p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <BatteryCharging className="w-4 h-4 text-[#D4FF00]" />
            电池版本与容量
          </h2>
          {batteryInfo && (
            <span className="text-xs text-slate-400">
              当前：{batteryInfo.battery_pack_label} · 生效容量{' '}
              <span className="text-[#D4FF00] font-medium">
                {batteryInfo.battery_capacity_effective_kwh} kWh
              </span>
              <span className="ml-1 text-slate-500">
                {batteryInfo.battery_capacity_source === 'override'
                  ? '（手动指定）'
                  : batteryInfo.battery_capacity_source === 'measured'
                    ? '（官方行程实测）'
                    : '（按标称估算）'}
              </span>
            </span>
          )}
        </div>

        <div className="text-xs text-slate-400 leading-relaxed space-y-1">
          <p>
            萤火虫有 <span className="text-slate-200">42.1 kWh 磷酸铁锂</span>（CLTC 420 km）与{' '}
            <span className="text-slate-200">60 kWh 三元锂</span>（CLTC 560 km）两款电池。
            默认自动识别：车端表显续航 ÷ SOC% 得到满电 CLTC 续航，约 420 km 判为 42.1 版、约 560 km 判为 60 版。
          </p>
          <p>
            可用容量不是标称值 —— 车端 SOC 窗口只覆盖电池的一部分，
            官方行程数据反推出来约为标称值的 94%，系统会自动用实测值换算能耗与功率。
          </p>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <div>
            <label className="text-xs text-slate-400">电池版本</label>
            <select
              value={batteryForm.battery_pack}
              onChange={(e) => setBatteryForm({ ...batteryForm, battery_pack: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            >
              <option value="auto">自动识别（推荐）</option>
              <option value="42.1">42.1 kWh 磷酸铁锂</option>
              <option value="60">60 kWh 三元锂</option>
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-400">可用容量手动覆盖 (kWh)</label>
            <input
              type="number"
              step="0.01"
              value={batteryForm.battery_capacity_override_kwh}
              placeholder={
                batteryInfo?.battery_capacity_measured_kwh
                  ? `留空 = 用实测 ${batteryInfo.battery_capacity_measured_kwh}`
                  : '留空 = 自动'
              }
              onChange={(e) =>
                setBatteryForm({ ...batteryForm, battery_capacity_override_kwh: e.target.value })
              }
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-200"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">CLTC 续航覆盖 (km)</label>
            <input
              type="number"
              value={batteryForm.cltc_range_km}
              placeholder={batteryInfo ? `留空 = 用 ${batteryInfo.cltc_range_km}` : '留空 = 自动'}
              onChange={(e) => setBatteryForm({ ...batteryForm, cltc_range_km: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-slate-200"
            />
          </div>
        </div>

        {batteryInfo?.battery_pack_detected && (
          <div className="text-xs text-slate-500">
            自动识别结果：
            <span className="text-slate-300">{batteryInfo.battery_pack_label}</span>
            {batteryInfo.battery_pack_user_set && '（已被手动锁定）'}
          </div>
        )}

        <div className="flex justify-end">
          <button
            onClick={saveBattery}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs"
          >
            <Save className="w-3.5 h-3.5" />
            保存电池设置
          </button>
        </div>
      </div>

      {/* 3. Access Security */}
      <div className="card-glass p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-white flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 text-[#D4FF00]" />
            访问安全（访问令牌）
          </h2>
          <div className="flex items-center gap-2">
            <button
              onClick={handleRotateToken}
              className="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-xl bg-slate-800 text-slate-200 text-xs hover:bg-slate-700"
            >
              重新生成令牌
            </button>
            <button
              onClick={handleShowToken}
              className="inline-flex items-center gap-1 px-3.5 py-1.5 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs"
            >
              <KeyRound className="w-3.5 w-3.5" />
              查看当前令牌
            </button>
          </div>
        </div>

        <div className="text-xs text-slate-400 leading-relaxed space-y-1.5">
          <p>所有管理接口都需要访问令牌；Stash 推送使用同一个令牌（X-Sync-Token）。浏览器端已保存的令牌存放在本机 localStorage。</p>
          <p className="text-slate-500">
            令牌也可从 NAS 上的 <code className="font-mono text-slate-400">data/access_token.txt</code> 读取，
            或在 compose 中用 <code className="font-mono text-slate-400">FIREFLYMATE_ACCESS_TOKEN</code> 固定指定。
          </p>
        </div>

        {currentToken && (
          <div className="bg-slate-900/70 border border-[#D4FF00]/30 rounded-xl p-3.5 space-y-2">
            <div className="text-xs text-slate-400">当前访问令牌（请立即复制保存，关闭后不再显示）</div>
            <div className="flex items-center gap-2">
              <code className="flex-1 min-w-0 text-xs text-[#D4FF00] font-mono break-all bg-slate-950/70 border border-slate-800 rounded-lg px-3 py-2">
                {currentToken}
              </code>
              <button
                onClick={() => {
                  navigator.clipboard?.writeText(currentToken)
                  setStatusMsg('访问令牌已复制到剪贴板')
                }}
                className="px-2.5 py-2 rounded-lg bg-slate-800 text-slate-200 hover:bg-slate-700 shrink-0"
                title="复制令牌"
              >
                <Copy className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}

        {tokenMsg && (
          <div className="text-xs text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-lg px-3 py-2">
            {tokenMsg}
          </div>
        )}
      </div>

      {/* 4. Notifications */}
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

      {/* 5. Reverse Geocoding (Amap / Tencent) */}
      <div className="card-glass p-5 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-white flex items-center gap-2">
              <MapPin className="w-4 h-4 text-[#D4FF00]" />
              地名解析（高德 / 腾讯地图 API Key，可选）
            </h2>
            <p className="text-xs text-slate-400 mt-1">
              用于把实时位置、行驶中/停放点、围栏外经纬度自动转为精确街道与 POI 地名（内置 100m 网格缓存，不重复消耗额度）
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              onClick={testGeocode}
              disabled={geocodeTesting}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-slate-800 text-slate-200 text-xs hover:bg-slate-700 disabled:opacity-60"
            >
              <Send className="w-3.5 h-3.5" />
              {geocodeTesting ? '测试中...' : '测试解析'}
            </button>
            <button
              onClick={saveGeocode}
              className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl bg-[#D4FF00] text-black font-semibold text-xs"
            >
              <Save className="w-3.5 h-3.5" />
              保存配置
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm">
          <div>
            <label className="text-xs text-slate-400">解析服务优先级</label>
            <select
              value={geocodeForm.provider}
              onChange={(e) => setGeocodeForm({ ...geocodeForm, provider: e.target.value })}
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            >
              <option value="auto">自动（高德优先，失败切腾讯）</option>
              <option value="amap">仅使用高德地图</option>
              <option value="tencent">仅使用腾讯位置服务</option>
              <option value="off">关闭（仅使用离线围栏与城市库）</option>
            </select>
          </div>
          <div>
            <label className="text-xs text-slate-400">
              高德 Web 服务 Key（lbs.amap.com · 选「Web服务」）
            </label>
            <input
              value={geocodeForm.amap_key}
              onChange={(e) => setGeocodeForm({ ...geocodeForm, amap_key: e.target.value })}
              placeholder="填入 32 位高德 Web 服务 Key（每日 5000 次免费）"
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">
              腾讯位置服务 Key（lbs.qq.com · 选「WebServiceAPI」）
            </label>
            <input
              value={geocodeForm.tencent_key}
              onChange={(e) => setGeocodeForm({ ...geocodeForm, tencent_key: e.target.value })}
              placeholder="填入腾讯位置服务 Key（如 XXXXX-XXXXX-...）"
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
          <div>
            <label className="text-xs text-slate-400">
              腾讯签名校验 Secret Key（SK，开启签名校验时必填）
            </label>
            <input
              value={geocodeForm.tencent_sk}
              onChange={(e) => setGeocodeForm({ ...geocodeForm, tencent_sk: e.target.value })}
              placeholder="若腾讯控制台选了「签名校验」，在此填入 SK；否则留空"
              className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-xl px-3 py-2 text-xs text-white"
            />
          </div>
        </div>

        {geocodeMsg && (
          <div className="text-xs text-slate-200 bg-slate-900/80 border border-slate-700/80 rounded-lg px-3 py-2">
            {geocodeMsg}
          </div>
        )}
      </div>

      {/* 6. Geofences */}
      <div className="card-glass p-5 space-y-4">
        <h2 className="text-base font-semibold text-white flex items-center gap-2">
          <MapPin className="w-4 h-4 text-emerald-400" />
          常用地点地理围栏与电价
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {fences.map((f) =>
            editingFenceId === f.id ? (
              <div
                key={f.id}
                className="bg-slate-900/90 border border-[#D4FF00]/60 rounded-xl p-3 space-y-2 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <input
                    value={editFence.name}
                    onChange={(e) => setEditFence({ ...editFence, name: e.target.value })}
                    placeholder="地点名称"
                    className="flex-1 bg-slate-950 border border-slate-700 rounded-lg px-2.5 py-1.5 text-white text-xs"
                  />
                  <select
                    value={editFence.category}
                    onChange={(e) =>
                      setEditFence({ ...editFence, category: e.target.value as Geofence['category'] })
                    }
                    className="bg-slate-950 border border-slate-700 rounded-lg px-2 py-1.5 text-white text-xs"
                  >
                    <option value="home">家</option>
                    <option value="work">公司</option>
                    <option value="charger">充电站</option>
                    <option value="swap_station">换电站</option>
                    <option value="other">其他</option>
                  </select>
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-0.5 text-[11px] text-slate-400">
                    <span>纬度</span>
                    <input
                      type="number"
                      step="0.0001"
                      value={editFence.latitude}
                      onChange={(e) => setEditFence({ ...editFence, latitude: Number(e.target.value) })}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs"
                    />
                  </label>
                  <label className="space-y-0.5 text-[11px] text-slate-400">
                    <span>经度</span>
                    <input
                      type="number"
                      step="0.0001"
                      value={editFence.longitude}
                      onChange={(e) => setEditFence({ ...editFence, longitude: Number(e.target.value) })}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs"
                    />
                  </label>
                  <label className="space-y-0.5 text-[11px] text-slate-400">
                    <span>半径 (m)</span>
                    <input
                      type="number"
                      step="10"
                      min="30"
                      value={editFence.radius_m}
                      onChange={(e) => setEditFence({ ...editFence, radius_m: Number(e.target.value) })}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs"
                    />
                  </label>
                  <label className="space-y-0.5 text-[11px] text-slate-400">
                    <span>电价 (元/度)</span>
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={editFence.price_per_kwh}
                      onChange={(e) => setEditFence({ ...editFence, price_per_kwh: Number(e.target.value) })}
                      className="w-full bg-slate-950 border border-slate-700 rounded-lg px-2 py-1 text-white text-xs"
                    />
                  </label>
                </div>
                <div className="flex items-center justify-end gap-1.5 pt-1">
                  <button
                    type="button"
                    onClick={() => setEditingFenceId(null)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-slate-800 text-slate-300 hover:bg-slate-700"
                  >
                    <X className="w-3 h-3" /> 取消
                  </button>
                  <button
                    type="button"
                    onClick={async () => {
                      if (!editFence.name.trim()) return
                      await api.updateGeofence(f.id, editFence)
                      setEditingFenceId(null)
                      setStatusMsg('地理围栏已更新！')
                      await load()
                    }}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#D4FF00] text-black font-semibold"
                  >
                    <Save className="w-3 h-3" /> 保存
                  </button>
                </div>
              </div>
            ) : (
              <div key={f.id} className="bg-slate-900/70 border border-slate-800 rounded-xl p-3 flex items-start justify-between">
                <div className="text-xs space-y-1">
                  <div className="text-sm font-semibold text-white">{f.name}</div>
                  <div className="text-slate-400">
                    {f.latitude.toFixed(4)}, {f.longitude.toFixed(4)} · 半径 {f.radius_m}m
                  </div>
                  <div className="text-[#D4FF00]">电价 ¥{f.price_per_kwh}/kWh</div>
                </div>
                <div className="flex items-center gap-0.5">
                  <button
                    type="button"
                    onClick={() => {
                      setEditingFenceId(f.id)
                      setEditFence({
                        name: f.name,
                        latitude: f.latitude,
                        longitude: f.longitude,
                        radius_m: f.radius_m,
                        price_per_kwh: f.price_per_kwh,
                        category: f.category || 'other',
                      })
                    }}
                    className="text-slate-500 hover:text-[#D4FF00] p-1"
                    title="编辑围栏"
                  >
                    <Pencil className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => api.deleteGeofence(f.id).then(load)}
                    className="text-slate-500 hover:text-rose-400 p-1"
                    title="删除围栏"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            )
          )}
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
