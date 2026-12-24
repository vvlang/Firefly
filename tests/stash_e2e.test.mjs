/**
 * 端到端模拟：真实执行 Stash 脚本 → 打到真实 NAS 接口 → 验证入账。
 *
 * 模拟「用户在 firefly App 里翻充电记录列表」：
 *   第 1 页请求 → 响应体脚本捕获 → 推送 NAS → 入账
 *   第 2 页请求 → 响应体脚本捕获 → 推送 NAS → 入账
 *   （两页订单数刻意相同，用于验证分页不会漏采）
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import vm from 'node:vm'
import http from 'node:http'

const __dirname = dirname(fileURLToPath(import.meta.url))
const ROOT = join(__dirname, '..')

const NAS = process.env.NAS_URL || 'http://127.0.0.1:8099'
const TOKEN = process.env.NAS_TOKEN || ''
const ARG = `${NAS}|${TOKEN}`

function extractScript(pythonFile, funcName) {
  const src = readFileSync(join(ROOT, pythonFile), 'utf8')
  const fnIdx = src.indexOf(`def ${funcName}(`)
  const marker = 'js = """'
  const start = src.indexOf(marker, fnIdx) + marker.length
  const end = src.indexOf('"""', start)
  return src.slice(start, end).replace(/\\\\/g, '\\')
}

function postJson(path, payload) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(payload)
    const url = new URL(path, NAS)
    const req = http.request(
      { hostname: url.hostname, port: url.port, path: url.pathname, method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(data),
                   'X-Sync-Token': TOKEN } },
      (res) => {
        let buf = ''
        res.on('data', (c) => (buf += c))
        res.on('end', () => {
          try { resolve({ status: res.statusCode, body: JSON.parse(buf) }) }
          catch { resolve({ status: res.statusCode, body: buf }) }
        })
      }
    )
    req.on('error', reject)
    req.write(data)
    req.end()
  })
}

/** 模拟 Stash 运行时执行脚本，httpClient.post 走真实 HTTP */
function runScript(js, { argument, request, response, store = {} }) {
  const posted = []
  const sandbox = {
    $argument: argument,
    $request: request,
    $response: response,
    $persistentStore: {
      read: (k) => (k in store ? store[k] : undefined),
      write: (v, k) => { store[k] = v; return true },
    },
    $httpClient: {
      post: (req, cb) => {
        posted.push(req)
        postJson(new URL(req.url).pathname, JSON.parse(req.body))
          .then((r) => cb(null, { status: r.status }, r.body))
          .catch((e) => cb(String(e), null, null))
      },
    },
    $notification: { post: () => {} },
    $done: () => {},
    console, JSON, Date, parseInt, encodeURIComponent,
  }
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(js, sandbox, { timeout: 5000 })
  return { posted, store }
}

function makeOrder(id, kwh, price, startTs, group) {
  return {
    order_id: id, type: 'charge', consume_power: kwh,
    start_time: startTs, end_time: startTs + 3600, charge_duration: 3600,
    status: 'finished', pay_status_desc: '已支付',
    actual_price: price, electricity_price: price * 0.75, service_price: price * 0.25,
    group_name: group, spot_name: group + ' 1号桩', operator_name: 'NIO Power', charge_model: '扫码充电',
  }
}

// 两页各 1 笔，JSON 长度相同（构造时补齐字段保证一致）
const page1Orders = [makeOrder('900000000000000101', 28.399, 44.55, 1788061182, '示例中心 蔚来超充站')]
const page2Orders = [makeOrder('900000000000000102', 18.200, 30.10, 1789000000, '上海嘉定区 蔚来超充站')]
// 让两页 JSON 长度一致
const pad = (arr, target) => {
  let s = JSON.stringify({ result_code: 'success', data: { list: { data: arr } } })
  while (s.length < target) {
    arr[0].group_name = arr[0].group_name + ' '
    s = JSON.stringify({ result_code: 'success', data: { list: { data: arr } } })
  }
  return s
}
const p1 = pad(page1Orders, 0)
const p2raw = JSON.stringify({ result_code: 'success', data: { list: { data: page2Orders } } })
const p2 = pad(page2Orders, p1.length)

console.log('=== 端到端：模拟 Stash 捕获两页订单列表 ===\n')
console.log(`  第 1 页响应体长度: ${p1.length}`)
console.log(`  第 2 页响应体长度: ${p2.length}  ${p1.length === p2.length ? '（刻意相同）' : ''}`)

const bodyJs = extractScript('backend/routers/settings.py', 'get_stash_charge_body_script')
const reqJs = extractScript('backend/routers/settings.py', 'get_stash_charge_script')

const store = {}

// --- 第 1 页 ---
const page1Url = 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=1&size=20&sign=SIG1'
const r1 = runScript(bodyJs, {
  argument: ARG,
  request: { url: page1Url },
  response: { status: 200, body: p1 },
  store,
})
console.log(`\n  第 1 页：推送 ${r1.posted.length} 次`)

// --- 第 2 页（关键：长度相同也必须推送）---
const page2Url = 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=2&size=20&sign=SIG2'
const r2 = runScript(bodyJs, {
  argument: ARG,
  request: { url: page2Url },
  response: { status: 200, body: p2 },
  store,
})
console.log(`  第 2 页：推送 ${r2.posted.length} 次  ${r2.posted.length === 1 ? '✓ 未被误判为重复' : '✗ 被误判为重复，漏采了！'}`)

// --- 请求脚本同时登记地址 ---
const rr = runScript(reqJs, {
  argument: ARG,
  request: { url: page1Url, headers: { Authorization: 'Bearer FAKE_TOKEN_FOR_TEST' } },
  store,
})
console.log(`  请求脚本：登记地址 ${rr.posted.length} 次 → ${rr.posted[0]?.url.replace(NAS, '')}`)

// 等待异步 HTTP 完成
await new Promise((r) => setTimeout(r, 2500))

console.log('\n=== 查询 NAS 账本 ===')
const res = await new Promise((resolve, reject) => {
  http.get(`${NAS}/api/v1/charges?limit=50`, { headers: { 'X-Access-Token': TOKEN } }, (r) => {
    let b = ''
    r.on('data', (c) => (b += c))
    r.on('end', () => resolve(JSON.parse(b)))
  }).on('error', reject)
})

const ids = (res.items || []).map((i) => i.external_order_id)
console.log(`  账本共 ${res.total} 条，本次应新增 2 笔（订单 101 / 102）`)
for (const it of res.items || []) {
  console.log(`    ${it.external_order_id || '(无订单号)'} | ${it.charge_type} | ${it.energy_added_kwh} kWh | ¥${it.cost_cny} | ${it.location_name}`)
}
const ok101 = ids.includes('900000000000000101')
const ok102 = ids.includes('900000000000000102')
console.log(`\n  第 1 页订单已入账: ${ok101 ? '✓' : '✗'}`)
console.log(`  第 2 页订单已入账: ${ok102 ? '✓' : '✗'}`)

console.log('\n=== Stash 捕获进度 ===')
const st = await new Promise((resolve, reject) => {
  http.get(`${NAS}/api/v1/charges/stash-status`, { headers: { 'X-Access-Token': TOKEN } }, (r) => {
    let b = ''
    r.on('data', (c) => (b += c))
    r.on('end', () => resolve(JSON.parse(b)))
  }).on('error', reject)
})
console.log(JSON.stringify(st, null, 2))

process.exit(ok101 && ok102 && r2.posted.length === 1 ? 0 : 1)
