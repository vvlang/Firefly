# FireflyMate · 蔚来萤火虫私有化车联网中心

🌐 **项目发布页**：[https://firefly.vvlang.com](https://firefly.vvlang.com)  
📦 **开源仓库**：[https://github.com/vvlang/Firefly](https://github.com/vvlang/Firefly)

专为 **蔚来萤火虫（firefly）** 打造的私有化 TeslaMate 风格车联网数据记录与分析平台，采用 **FastAPI + SQLite (WAL) + React** 单容器架构，开箱即部署到 **飞牛 NAS（fnOS）**、群晖、威联通或任意 Docker 主机。

> 🔒 **安全承诺：100% 严格只读，零写入、零控车**  
> 本项目内置代码级只读白名单与控车路径黑名单，仅允许向官方服务端发起只读 `GET` 状态与行程查询，绝不调用任何锁车、解锁、空调、唤醒或修改车辆配置的接口；所有数据仅保存在你本地的 SQLite 数据库中，不经过任何第三方服务器。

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
- **能耗与停放掉电分析**：近 30 日行驶里程、温度/车速区间电耗分布、停放吸血鬼掉电追踪。
- **极简接入与自动续期**：支持 **iOS Stash 单域名无感自动续期**，也支持 **一键粘贴 Stream 抓包全文自动配置**。
- **消息推送告警**：支持 Bark、企业微信机器人、Server酱、自定义 Webhook（充电完成、换电完成、低电量、异常掉电、Token 过期提醒）。

---

## 飞牛 NAS（fnOS）一键部署

1. 下载本仓库代码到飞牛 NAS（例如 `/vol1/1000/docker/fireflymate`）。
2. 打开飞牛网页端 **Docker → Compose → 新增项目**：
   - 项目名称：`fireflymate`
   - 路径：选择上述文件夹（自动识别 `docker-compose.yml`）
   - 点击 **构建并启动**。
3. 浏览器访问 `http://<你的飞牛IP>:8090`。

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
1. 打开 FireflyMate **「系统设置」**，点击复制 **Stash 覆写链接**（形如 `http://<飞牛IP>:8090/api/v1/settings/stash.stoverride`）。
2. 在 Stash 中开启 MITM 证书，进入 **覆写 → 从 URL 下载** 粘贴并启用。
3. 以后每次打开 firefly App，Stash 都会静默将最新凭据同步给飞牛 NAS（仅针对 `icar.firefly.com.cn` 单域名只读捕获，10 分钟去重，原样放行）。

---

## 版权与许可

Copyright © 2026 **AIYeon** · Developer: **vvlang**  
本项目基于 [MIT License](LICENSE) 开源发布。
