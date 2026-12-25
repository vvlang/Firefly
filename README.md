# FireflyMate · 蔚来萤火虫私有化车联网中心

🌐 **项目发布页**：[https://firefly.vvlang.com](https://firefly.vvlang.com)  
📦 **开源仓库**：[https://github.com/vvlang/Firefly](https://github.com/vvlang/Firefly)

专为 **蔚来萤火虫（firefly）** 打造的私有化 TeslaMate 风格车联网数据记录与分析平台，采用 **FastAPI + SQLite (WAL) + React** 单容器架构，开箱即部署到 **飞牛 NAS（fnOS）**、群晖、威联通或任意 Docker 主机。

> 🔒 **安全承诺：100% 严格只读，零写入、零控车**  
> 本项目内置代码级只读白名单与控车路径黑名单，仅允许向官方服务端发起只读 `GET` 状态与行程查询，绝不调用任何锁车、解锁、空调、唤醒或修改车辆配置的接口；所有数据仅保存在你本地的 SQLite 数据库中，不经过任何第三方服务器。

> 🔑 **访问令牌保护（v1.1 起默认开启）**  
> 所有管理接口都需要访问令牌：浏览器端用 `X-Access-Token` 请求头，Stash 推送用 `X-Sync-Token`。  
> 令牌首次启动时自动生成随机强随机串，并写入 `./data/access_token.txt`（权限 600）。  
> 想自己指定：在 `docker-compose.yml` 里设 `FIREFLYMATE_ACCESS_TOKEN=你的随机串`（≥16 位）。  
> 浏览器首次访问需粘贴令牌；可在「系统设置 → 访问安全」里查看、轮换令牌。  
> 轮换后旧令牌立即失效，请同步更新 Stash 覆写链接与手机端配置。

## 实机运行截图

| 车况总览 | 行程轨迹与能耗拆解 |
| :---: | :---: |
| ![车况总览](docs/screenshots/dashboard.png) | ![行程轨迹](docs/screenshots/trips.png) |

| 能耗分析 | 极简系统设置 |
| :---: | :---: |
| ![能耗分析](docs/screenshots/analytics.png) | ![系统设置](docs/screenshots/settings.png) |

---

## 核心特性

- **实时车况大屏**：电量 SOC 环、CLTC + 动态实际双续航、四轮胎压与胎温、车内外温度、空调、门窗闭锁、守卫/宠物/露营模式、固件版本、高德底图 GCJ-02 零偏移定位。
- **一键同步全部历史行程**：自动按月拉取提车至今的全部历史行程，包含官方逐秒高精度轨迹、原生车速曲线、起止 SOC、百公里电耗、驱动/动能回收/空调能耗拆解及官方驾驶评价。
- **充电与换电账本**：自动识别直流快充、交流家充与蔚来换电，结合常用地点地理围栏自动统计费用。
- **一键导入全部官方充电订单**：一次粘贴多段抓包（订单详情 / 订单列表 / 车况 status），递归识别全部订单逐笔幂等入账，含电费与服务费拆解；车况抓包还能还原最近一次充电时段。
- **能耗与停放掉电分析**：近 30 日行驶里程、温度/车速区间电耗分布、停放吸血鬼掉电追踪。
- **电池版本自动识别与容量自校准**：自动区分 42.1 kWh 磷酸铁锂（CLTC 420 km）与 60 kWh 三元锂（CLTC 560 km）两款电池；用官方行程的 `dump_energy ÷ SOC` 反推真实可用容量（约为标称值的 94%），能耗、功率、百公里电耗全部按实测容量换算，不再用标称值高估约 6%。
- **极简接入与自动续期**：支持 **iOS Stash 单域名无感自动续期**，也支持 **一键粘贴 Stream 抓包全文自动配置**。
- **消息推送告警**：支持 Bark、企业微信机器人、Server酱、自定义 Webhook（充电完成、换电完成、低电量、异常掉电、Token 过期提醒）。

---

## 飞牛 NAS（fnOS）一键部署（免编译直拉镜像）

Docker Hub 预构建镜像 **`vvlang/fireflymate:latest`** 原生支持 `linux/amd64` 与 `linux/arm64` 双架构（飞牛 x86 NAS、群晖、树莓派、ARM NAS 全兼容）：

1. 打开飞牛网页端 **Docker → Compose → 新增项目**：
   - 项目名称：`fireflymate`
   - 路径：选择任意空目录（如 `/vol1/1000/docker/fireflymate`）
   - 选择 **创建 `docker-compose.yml`**，粘贴以下配置并点击 **启动**：
   ```yaml
   services:
     fireflymate:
       image: vvlang/fireflymate:latest
       container_name: fireflymate
       restart: unless-stopped
       ports:
         - "8090:8090"
       environment:
         - TZ=Asia/Shanghai
       volumes:
         - ./data:/app/data
   ```
2. 浏览器访问 `http://<你的飞牛IP>:8090`。
3. 首次进入会要求填写**访问令牌**：打开 NAS 上的 `./data/access_token.txt`（或 `docker logs fireflymate`）复制粘贴即可。

---

## 1 分钟连接你的萤火虫（任选一种方式）

### 方式一：iPhone Stream 抓包保姆级教程（所有车友通用，2 分钟搞定）
1. **安装并信任证书**：在 App Store 下载免费工具 **Stream** → 打开点击「HTTPS 抓包」安装 CA 证书 → 在 iPhone **设置 → 通用 → VPN与设备管理** 安装描述文件 → 再到 **设置 → 通用 → 关于本机 → 证书信任设置** 开启对 Stream 证书的完全信任。
2. **抓取实时车况请求**：回到 Stream 点击 **「开始抓包」** → 打开 **firefly 萤火虫 App** 进入「爱车」首页**下拉刷新一次** → 切回 Stream 点击 **「停止抓包」**。
3. **复制整段抓包文本**：在 Stream「抓包历史」里筛选域名 `icar.firefly.com.cn`，找到路径含 `/api/2/rvs/vehicle/.../status`（状态码 `200`）的请求，导出/复制整段抓包文本。
4. **一键粘贴自动连接**：打开 FireflyMate **「系统设置」**，把整段文本粘贴进「方式一：一键粘贴抓包文本」框，点 **「一键识别并连接」**（系统自动提取 `status_url` 和 `Authorization`，并自动推导历史行程接口，无需再抓第二条包）。
5. **一键同步历史行程**：进入 **「行程轨迹」** 页面，点击 **「一键同步全部历史行程」**，即可拉回提车至今的所有逐秒轨迹与能耗拆解！

> ⚠️ **安全与避坑提示**：抓包文本中的 `Authorization: Bearer ...` 属于个人登录凭证，请仅粘贴到自己部署的私有实例，切勿发到公开群聊；抓包完成后记得停止 Stream。

### 方式二：iOS Stash 无感自动续期（推荐）
1. 打开 FireflyMate **「系统设置」**，点击复制 **Stash 覆写链接**（形如 `http://<飞牛IP>:8090/api/v1/settings/stash.stoverride?token=...`，链接自带访问令牌）。
2. 在 Stash 中开启 MITM 证书，进入 **覆写 → 从 URL 下载** 粘贴并启用。
3. 以后每次打开 firefly App，Stash 都会静默将最新凭据同步给飞牛 NAS（仅针对 `icar.firefly.com.cn` 单域名只读捕获，10 分钟去重，原样放行）。

---

## 充电账单：一键导入全部官方订单

### 为什么需要 Stash（先看这条，省得白折腾）

蔚来官方接口对**完整 URL（path + 整串 query）** 做 sha256 签名。实测结论：

| 尝试 | 结果 |
| :--- | :--- |
| 原样重放已签名的地址 | 200 成功（**签名长期有效，不按时间过期**） |
| 追加 `page=2` / 改 `timestamp` / 换 `order_id` | `sign_failed` |
| 换任意路径（`/list`、`/history`…共 11 个候选） | `sign_failed` |
| 裸访问（不带 sign） | `invalid_param` |
| 网关免签接口（`gateway-front-external.nio.com`） | `api_not_accessible` |

签名含蔚来服务端 secret，**本地算不出来**（已逆向 340+ 种组合零命中）。因此：

- ❌ NAS **无法自己翻页**，也无法拼出其它订单的详情地址；
- ❌ 仅凭「系统设置」里保存的授权信息，**拿不到全量订单**；
- ✅ 唯一可行：**让手机 App 自己去翻页**，把每一页的响应体抓回来。

### 路线 A：Stash 自动捕获（推荐，拿全量订单）

1. 打开 FireflyMate **「系统设置」**，点「复制覆写链接」（链接自带访问令牌）。
2. Stash → 开启 MITM 证书 → **覆写 → 从 URL 下载** → 粘贴 → 启用。
3. **打开 firefly App 的充电记录列表，向下翻页**（翻几页就抓几页）。

每一页的响应体都会自动推送到 NAS 并逐笔幂等入账。进度可在「充电换电 → 导入充电信息 → Stash 自动捕获」里看到（已捕获订单数 / 批次 / 最近捕获时间）。

> 覆写含两条脚本，职责不重叠：
> - **响应体脚本**：把订单数据推给 NAS 入账（主力，一次可入账整页多笔）；
> - **请求脚本**：只登记「已签名的地址」，供日后重放核对（签名长期有效），不重复入账。

### 路线 B：批量粘贴（无 Stash 时的兜底）

「充电换电 → 导入充电信息」，把 Stream 里抓到的充电请求（单笔订单详情 / 订单列表响应 / 车况 status）**直接多段拼接**粘进文本框，点「一键导入全部」。系统会递归找出其中**全部**订单逐笔幂等入账，并给出「新增 / 更新 / 融合 / 跳过 / 失败 / 待补详情」的逐笔结果。

粘贴 **icar.firefly.com.cn 车况抓包**还能还原「车端最近一次充电时段」——官方订单没抓到时至少不漏这笔；官方订单到位后会自动与该时段对账补上度数与费用。

---

## 维护数据库的红线

> 2026-12-24 的教训：一段临时清理脚本里写了没有 WHERE 的 `DELETE FROM trips`，
> 直接作用在 NAS 真实库上，抹掉了 306 条真实行程与 87910 条轨迹点。
> 这类操作现在由代码直接拦截，别再手写裸 SQL。

**规则：所有数据库写操作走 `tools/safe_db.py`（本地）或 `tools/nas_db.sh`（NAS），不要手写 `sqlite3.connect(...).execute(...)`。**

```bash
# NAS 上（默认只读 / 只在副本上写）
bash tools/nas_db.sh stats                              # 各表行数与自增序列
bash tools/nas_db.sh query "SELECT COUNT(*) FROM trips" # 只读查询
bash tools/nas_db.sh exec "UPDATE ... WHERE ..."        # 在副本上执行

# 真库写入：自动停容器 → 备份 → 单事务 → 拉起容器
bash tools/nas_db.sh exec --prod "DELETE FROM ... WHERE ..."
```

两道硬约束（`backend/db_guard.py`）：

| 约束 | 行为 |
| :--- | :--- |
| 目标护栏 | 生产库（NAS `/vol1/.../fireflymate.db`、容器内 `/app/data/fireflymate.db`）默认拒绝写入，必须显式 `allow_production=True` |
| 语句护栏 | 没有 WHERE 的 `DELETE` / `UPDATE`，以及 `TRUNCATE` / `DROP TABLE`，一律拒绝 |

本地开发同理：

```bash
python3 tools/safe_db.py stats data/fireflymate.db
python3 tools/safe_db.py exec data/fireflymate.db "DELETE FROM ... WHERE ..."  # 默认在副本上跑
```

---

## 版权与许可

Copyright © 2026 **AIYeon** · Developer: **vvlang**  
本项目基于 [MIT License](LICENSE) 开源发布。
