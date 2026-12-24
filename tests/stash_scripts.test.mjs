/**
 * Stash 脚本自动化测试。
 *
 * Stash 脚本跑在手机上，无法真机验证；这里用 Node 模拟 Stash 运行时
 * （$argument / $request / $response / $persistentStore / $httpClient / $notification / $done），
 * 对脚本做行为级断言。
 *
 * 运行：node tests/stash_scripts.test.mjs
 */
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, join } from 'node:path'
import vm from 'node:vm'

const __dirname = dirname(fileURLToPath(import.meta.url))
const ROOT = join(__dirname, '..')

let passed = 0
let failed = 0

function assert(cond, msg) {
  if (cond) {
    passed++
    console.log(`  ✓ ${msg}`)
  } else {
    failed++
    console.log(`  ✗ ${msg}`)
  }
}

function assertEqual(actual, expected, msg) {
  assert(
    actual === expected,
    `${msg}（期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}）`
  )
}

/** 从 Python 源码里抽出 stash 脚本 JS（脚本以 js = """...""" 定义） */
function extractScript(pythonFile, funcName) {
  const src = readFileSync(join(ROOT, pythonFile), 'utf8')
  const fnIdx = src.indexOf(`def ${funcName}(`)
  if (fnIdx < 0) throw new Error(`未找到函数 ${funcName}`)
  const marker = 'js = """'
  const start = src.indexOf(marker, fnIdx)
  if (start < 0) throw new Error(`未找到 ${funcName} 里的 js 定义`)
  const bodyStart = start + marker.length
  const end = src.indexOf('"""', bodyStart)
  if (end < 0) throw new Error(`未找到 ${funcName} 的 js 结束`)
  // Python 三引号里的 \\ 需要还原成 JS 源码里的 \
  return src.slice(bodyStart, end).replace(/\\\\/g, '\\')
}

/** 模拟 Stash 运行时执行脚本，返回收集到的副作用 */
function runScript(js, { argument, request, response, store = {} }) {
  const posted = []
  const notifications = []
  let doneCalled = false

  const sandbox = {
    $argument: argument,
    $request: request,
    $response: response,
    $persistentStore: {
      read: (k) => (k in store ? store[k] : undefined),
      write: (v, k) => {
        store[k] = v
        return true
      },
    },
    $httpClient: {
      post: (req, cb) => {
        posted.push(req)
        if (typeof cb === 'function') cb(null, { status: 200 }, 'ok')
      },
    },
    $notification: {
      post: (title, subtitle, body) => notifications.push({ title, subtitle, body }),
    },
    $done: (v) => {
      doneCalled = true
    },
    console,
    JSON,
    Date,
    parseInt,
    encodeURIComponent,
  }
  sandbox.globalThis = sandbox

  vm.createContext(sandbox)
  vm.runInContext(js, sandbox, { timeout: 5000 })

  return { posted, notifications, doneCalled, store }
}

const TOKEN = 'test-sync-token'
const BASE = 'http://127.0.0.1:8090'
const ARG = `${BASE}|${TOKEN}`

const ORDER_BODY = JSON.stringify({
  result_code: 'success',
  data: {
    order_id: '900000000000000001',
    type: 'charge',
    consume_power: 28.399,
    start_time: 1788061182,
    end_time: 1788064664,
    charge_duration: 3481,
    status: 'finished',
    actual_price: 44.55,
    electricity_price: 33.65,
    service_price: 10.9,
    group_name: '示例中心 蔚来超充站',
  },
})

// 两页订单，**长度刻意相同**——这正是原去重键会出 bug 的场景
const page1 = JSON.stringify({
  data: { list: { data: [
    { order_id: '111', consume_power: 10, actual_price: 20, start_time: 1, end_time: 2 },
  ] } },
})
const page2 = JSON.stringify({
  data: { list: { data: [
    { order_id: '222', consume_power: 10, actual_price: 20, start_time: 3, end_time: 4 },
  ] } },
})
assertEqual(page1.length, page2.length, '前置条件：两页响应体长度相同')

console.log('\n=== 响应体脚本（stash-charge-body-script.js）===')
{
  const js = extractScript('backend/routers/settings.py', 'get_stash_charge_body_script')

  const r1 = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/900000000000000001?sign=x' },
    response: { status: 200, body: ORDER_BODY },
    store: {},
  })
  assert(r1.doneCalled, '脚本调用了 $done')
  assertEqual(r1.posted.length, 1, '推送了 1 次')
  assertEqual(r1.posted[0].url, `${BASE}/api/v1/charges/sync-order`, '推送到 sync-order 接口')
  assertEqual(r1.posted[0].headers['X-Sync-Token'], TOKEN, '带上 X-Sync-Token')
  const body = JSON.parse(r1.posted[0].body)
  assertEqual(body.body_text, ORDER_BODY, '原样带上响应体')
  assert(body.order_url.includes('/charge/order/900000000000000001'), '带上订单地址')

  console.log('\n  --- 关键回归：两页长度相同都必须被推送 ---')
  const shared = {}
  const p1 = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=1&sign=x' },
    response: { status: 200, body: page1 },
    store: shared,
  })
  const p2 = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=2&sign=x' },
    response: { status: 200, body: page2 },
    store: shared,
  })
  assertEqual(p1.posted.length, 1, '第 1 页已推送')
  assertEqual(p2.posted.length, 1, '第 2 页（长度相同）也必须推送 —— 不能被误判为重复')

  console.log('\n  --- 同一页短时间内不重复推送 ---')
  const store2 = {}
  runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=1&sign=x' },
    response: { status: 200, body: page1 },
    store: store2,
  })
  const again = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?page=1&sign=x' },
    response: { status: 200, body: page1 },
    store: store2,
  })
  assertEqual(again.posted.length, 0, '30 秒内重复同一页不推送')

  console.log('\n  --- 各类异常输入都不应推送 ---')
  const nonCharge = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/api/2/rvs/vehicle/x/status?sign=x' },
    response: { status: 200, body: ORDER_BODY },
    store: {},
  })
  assertEqual(nonCharge.posted.length, 0, '非充电接口不推送')

  const noOrder = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=x' },
    response: { status: 200, body: '{"result_code":"success","data":{}}' },
    store: {},
  })
  assertEqual(noOrder.posted.length, 0, '响应体无 order_id 不推送')

  const errResp = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=x' },
    response: { status: 403, body: ORDER_BODY },
    store: {},
  })
  assertEqual(errResp.posted.length, 0, '非 200 响应不推送')

  const noArg = runScript(js, {
    argument: '',
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=x' },
    response: { status: 200, body: ORDER_BODY },
    store: {},
  })
  assertEqual(noArg.posted.length, 0, '缺少 baseUrl 不推送')

  const thrown = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/list?sign=x' },
    response: { status: 200, body: null },
    store: {},
  })
  assert(thrown.doneCalled, '响应体为 null 时仍正常 $done（不崩溃）')
}

console.log('\n=== 请求脚本（stash-charge-script.js）===')
{
  const js = extractScript('backend/routers/settings.py', 'get_stash_charge_script')

  const r = runScript(js, {
    argument: ARG,
    request: {
      url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/900000000000000001?sign=x',
      headers: { Authorization: 'Bearer REAL_TOKEN', 'User-Agent': 'app_uni/2.11.1' },
    },
    store: {},
  })
  assert(r.doneCalled, '脚本调用了 $done')
  assertEqual(r.posted.length, 1, '推送了 1 次')
  assertEqual(r.posted[0].url, `${BASE}/api/v1/charges/remember-url`, '推送到 remember-url（只登记地址）')
  assert(
    !r.posted[0].url.includes('sync-order'),
    '不得再推到 sync-order（否则与响应体脚本重复入账）'
  )
  const body = JSON.parse(r.posted[0].body)
  assertEqual(body.authorization, 'Bearer REAL_TOKEN', '带上 Authorization')
  assert(body.order_url.includes('/charge/order/900000000000000001'), '带上订单地址')

  console.log('\n  --- 无 Authorization 不推送 ---')
  const noAuth = runScript(js, {
    argument: ARG,
    request: { url: 'https://app.firefly.com.cn/cas/app/api/v1/charge/order/x?sign=x', headers: {} },
    store: {},
  })
  assertEqual(noAuth.posted.length, 0, '缺少 Authorization 不推送')

  console.log('\n  --- 非充电接口不推送 ---')
  const nonCharge = runScript(js, {
    argument: ARG,
    request: { url: 'https://icar.firefly.com.cn/api/2/rvs/vehicle/x/status?sign=x', headers: { Authorization: 'Bearer T' } },
    store: {},
  })
  assertEqual(nonCharge.posted.length, 0, '非充电接口不推送')
}

console.log('\n=== 凭据续期脚本（stash-script.js）===')
{
  const js = extractScript('backend/routers/settings.py', 'get_stash_script')
  const r = runScript(js, {
    argument: ARG,
    request: {
      url: 'https://icar.firefly.com.cn/api/2/rvs/vehicle/x/status?sign=x',
      headers: { Authorization: 'Bearer REAL_TOKEN', 'User-Agent': 'app_uni/2.11.1' },
    },
    store: {},
  })
  assert(r.doneCalled, '脚本调用了 $done')
  assertEqual(r.posted.length, 1, '推送了 1 次')
  assertEqual(r.posted[0].url, `${BASE}/api/v1/settings/push-credentials`, '推送到 push-credentials')
  const body = JSON.parse(r.posted[0].body)
  assertEqual(body.authorization, 'Bearer REAL_TOKEN', '带上 Authorization')
  assert(body.status_url.includes('/status'), '带上 status 地址')
}

console.log(`\n${'='.repeat(46)}`)
console.log(`通过 ${passed} 项，失败 ${failed} 项`)
process.exit(failed > 0 ? 1 : 0)
