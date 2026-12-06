# wxhook — 微信消息收发接口

微信 Windows 版的**消息收发接口**：HTTP 发送消息、WebSocket 实时接收消息，供自己的程序（客服机器人、通知系统、对账脚本等）调用。
不模拟点击、不做屏幕识别，消息的收发都由微信自身完成，稳定性与微信一致。

## 界面预览

**消息**：实时接收（最近 50 条），自动区分群聊 / 单聊与发言人，文本、图片、文件、小程序、引用都有对应展示，图片可点开看大图。

![消息面板](static/wxhook-消息面板.png)

**自动回复**：总开关 → 回复范围（所有人 / 所有群聊 / 只回复白名单 / 不回复黑名单）→ 关键词回复 → AI 回复，逐层收敛；命中关键词优先，其余交给 AI。

![自动回复](static/wxhook-自动回复.png)

**定时消息**：一次性任务，到点自动加入发送队列；逐联系人回填发送结果，可查记录、可取消。

![定时消息](static/wxhook-定时消息.png)

## 功能总览

### 实时接收（WebSocket）

- 文本、图片、文件、引用回复、链接、小程序、视频、语音等消息**毫秒级推送**
- 自动区分**私聊 / 群聊**，群消息带**发言人**
- 自动识别 **@**：谁被 @ 了、是否 @ 了我、是否 @ 全体
- 自动识别**引用关系**：引用了谁、被引用的原文、被引用的消息类型
- 图片 / 文件消息自带文件名、大小、下载参数
- 默认**不在磁盘上保存任何收到的内容**（只有事件通知）；需要文件时按需保存（见下）

### 发送（HTTP，自带全局发送队列与限速）

- 发**文本**：私聊、群聊，支持 **@ 指定成员**（联系人、群成员接口可直接查到 wxid）
- 发**文件**、发**图片**：给本地路径即可，私聊群聊都支持，中文文件名没问题
- 发**引用回复**：引用任意一条消息回复（文本、图片、文件消息都能引用），只需提供那条消息的 ID
- **全部发送进入全局队列、自动限速**（保护账号安全）：
  - 同一会话连续发消息：每条之间随机间隔 **1~2 秒**
  - 切换到另一个会话：随机间隔 **3~4 秒**
  - 调用后立即返回排队号（`{"id", "position"}`），发送结果用 `GET /api/queue?id=` 查询（排队中 / 发送中 / 已发 / 失败+原因）
  - 任意时刻只有一条消息在发送，多线程 / 多进程调用方无需自己控制节奏
  - **队列落盘、重启不丢**：条目实时写入 `logs/send_queue.db`，服务重启后没发完的继续发；重启时正发到一半的那条标成失败（结果未知，不自动重发以免重复），重启前的条目也能按排队号查到。同一时间只能有一个接口服务使用这个队列

### 图片与文件的按需取用

- **保存图片到指定目录**：给一条图片消息的 ID + 目标目录，返回保存后的文件路径；清晰度可选（高清 / 中图 / 缩略图），微信私有的 wxgf 格式自动转成 jpg
- 收到图片时会自动让微信把**中图**下载到微信自己的缓存（不占用你的目录，可在设置里关闭），因此按需保存时**不需要有人在聊天窗口里点开过图片**就能拿到清晰版
- **保存文件到指定目录**：给一条文件消息的 ID + 目标目录，返回文件路径；仅支持微信里已经下载过的文件（界面上点过"下载"的），没下载过的会明确提示
- 如果你更希望"收到就自动保存"，也提供开关（默认关）

### 辅助能力

- **联系人查询**（按关键字过滤）、**群与群成员查询**
- **运行状态查询**（微信进程 / 接口服务 / 授权状态）
- 行为开关：自动补下载中图（默认开）、收到图片自动落盘（默认关）
- **发送队列与限速**（见上），单线程逐条发送
- **环境检测**：`python -m wxhook.envcheck --json` 一次查出微信安装目录、版本是否符合、进程、升级器、数据目录和密钥情况
- **接口文档**：<http://127.0.0.1:8765/docs>（Swagger，静态资源随项目分发，不依赖外网 CDN）

### 自动化（接口服务内置，配套桌面客户端）

以下功能由接口服务在后台执行，桌面客户端只是管理界面；每一项也都能直接调接口：

- **自动回复**：总开关 → 回复范围（回复所有人 / 回复所有群聊 / 只回复白名单 / 不回复黑名单，名单从联系人里勾选）
  - **关键词回复**：关键词和回复内容一一对应，收到的消息里包含关键词就回复（不区分大小写）
  - **AI 回复**：填 API Base URL、消息格式（OpenAI 兼容 / Anthropic / Gemini）、模型、API Key；内置提示词可改。会带上该会话最近 10 条、30 分钟内的消息作上下文。接口限流（HTTP 429）时每 3 秒自动重试，一条消息从第一次请求起连同重试不超过 120 秒；"测试连接"也是同样的策略
  - 命中关键词优先用关键词回复，其余消息才交给 AI；同一会话 3 秒内不重复回复；只回复别人发来的消息
- **定时消息**：一次性任务。选好联系人（可多选）和时间，内容支持文本、图片、文件任意组合，到点后自动加入发送队列，按 文本 → 图片 → 文件 分别发送；每个联系人都有成功 / 失败记录。到点时服务没开着，24 小时内补发，超过则记为失败
- **最近消息**：接口服务启动后收到的消息（内存里保留最近 500 条），供面板显示
- **微信掉线通知**：检测到微信退出或连接断开时，通过企业微信 / 钉钉群机器人发一条通知（一次掉线只发一条）

### 桌面客户端（`client/`，Electron + Vue 3 + Element Plus）

- 打开即检测本机微信：没检测到就引导选择安装目录，版本不符给出 **4.1.12.55** 的下载地址
- 检测通过后停在启动页，点**立即开始**才启动连接服务和接口服务；**已经在运行的直接复用，不会重复启动**（两份连接服务同时注入会让微信崩溃）
- 本地没有解密密钥时，先说明原因、征得同意后再重启微信捕获，过程分步实时反馈
- 四个页面：消息（最近 50 条，实时更新，图片缩略图可点开）、自动回复、定时消息、软件设置
- 窗口标题栏是应用自己画的，没有系统自带的控制条：左上角是品牌标识，右上角是最小化 / 最大化 / 关闭；顶部这一条可以拖动窗口，双击最大化，拖到屏幕边缘照样分屏
- 弹窗都在窗口中居中，内容多时只在弹窗内部滚动（标题和底部按钮不动）；滚动条是细线样式，鼠标移到可滚动的区域上才显示
- 程序图标是一个简约风的机器人；窗口、任务栏、托盘和界面里用的是同一个图样
- **点关闭不是退出**：窗口收进托盘，连接器、网关和自动回复照常在后台运行。单击托盘图标（或再启动一次客户端）把窗口找回来；在托盘图标上右键 →**退出**，确认后才真正退出。Windows 11 上新的托盘图标默认收在通知区域的溢出菜单里

## 接口一览

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/status` | 运行状态 |
| GET | `/api/contacts?query=` | 联系人（可按 wxid / 昵称 / 备注过滤） |
| GET | `/api/chatrooms` | 群列表及成员 |
| POST | `/api/send/text` | 发文本：`{to, text, at?: [wxid…]}` |
| POST | `/api/send/file` | 发文件：`{to, path, name?}` |
| POST | `/api/send/image` | 发图片：`{to, path, name?}` |
| POST | `/api/send/quote` | 发引用回复：`{to, text, refer}`（`refer` = 被引用消息的 ID） |
| GET | `/api/queue?id=` | 查询发送队列：不带 `id` 看全部；带 `id` 查单条状态与结果 |
| POST | `/api/image/save` | 按需保存图片：`{to, svrid, variant?: best\|hd\|mid\|thumb, out_dir?}` → 返回 `path` |
| GET | `/api/image?to=&svrid=&variant=` | 同上，直接返回图片文件内容 |
| POST | `/api/file/save` | 按需保存文件：`{to, svrid, out_dir?}` → 返回 `path` |
| GET / POST | `/api/image/config` | 开关：`auto: 0\|1` 自动补下载中图（默认开）；`autosave: true\|false` 收到图片自动落盘（默认关） |
| GET | `/api/messages/recent?limit=&source=` | 最近消息（面板用，最新的在前；`source` 可选 all / group / private） |
| GET / PUT | `/api/autoreply/settings` | 自动回复：`enabled`、`scope`（all / group / whitelist / blacklist）、`whitelist`、`blacklist`、`keyword_enabled` |
| GET / POST / PUT / DELETE | `/api/autoreply/keywords`、`/api/autoreply/keywords/{id}` | 关键词规则：查列表、添加、修改、删除 |
| GET / PUT、POST | `/api/autoreply/ai`、`/api/autoreply/ai/test` | AI 回复配置；用给定或已保存的配置测试连接 |
| GET / POST、GET、POST | `/api/schedule/tasks`、`/api/schedule/tasks/{id}`、`/api/schedule/tasks/{id}/cancel` | 定时任务：列表 / 创建、详情（逐联系人结果）、取消 |
| GET / PUT、POST | `/api/settings`、`/api/settings/notify/test` | 软件设置（自动下载、掉线通知的渠道和 Webhook）；发测试通知 |
| GET | `/api/automation/log` | 自动回复、定时任务、掉线通知的动作记录 |
| GET | `/docs` | 接口文档（Swagger） |
| WS | `/ws/messages` | 实时消息推送 |

所有接口返回 JSON；`to` 都填会话 ID（私聊为对方 wxid，群聊为 `xxx@chatroom`）。

## 快速开始

环境要求：Windows 10/11 x64、微信 Windows 版 **4.1.12.55**（其它版本未适配，微信升级可能失效）、Python 3.10+。
微信安装包下载：<https://github.com/cscnk52/wechat-windows-versions/releases/tag/v4.1.12.55>
微信安装位置与数据目录默认自动发现（注册表 `HKCU\Software\Tencent\Weixin` 的 `InstallPath` / `FileSavePath`，数据目录还会回退到微信配置 `%APPDATA%\Tencent\xwechat\config`）。绿色版微信用环境变量 `WXHOOK_EXE` 或 `--exe` 指定 `Weixin.exe`；自动发现不到数据目录时按提示设置 `WXHOOK_STORAGE`（示例）：`setx WXHOOK_STORAGE "C:\xwechat_files\wxid_你的ID_数字\db_storage"`（设置后重开终端生效）

```powershell
# 1) 启动连接服务：自动感知微信主进程 PID；微信没运行会先拉起并自动点击“进入微信”登录，再 attach
.venv\Scripts\python.exe research\gateway.py
#    也可指定 PID：research\gateway.py attach:<pid>；绿色版：research\gateway.py --exe D:\path\Weixin.exe

# 2) 启动接口服务（默认 http://127.0.0.1:8765）
.venv\Scripts\python.exe -m wxhook.server

# 3) 可选：实时观察推送
.venv\Scripts\python.exe scripts\ws_watch.py
```

**方式二：桌面客户端**（推荐日常使用，需要 Node.js 22，自带 corepack）。第一次使用先装依赖，之后一条命令启动：
```powershell
cd client
corepack pnpm install        # 仅第一次：下载依赖和 Electron（二进制走国内镜像，约 100MB）
corepack pnpm start          # 编译并启动客户端；客户端会自己启动上面第 1、2 步的两个进程
```

环境检测通过后客户端停在启动页，点"立即开始"才会启动连接服务和接口服务并进入主界面。启动时如果发现连接服务 / 接口服务已经在运行，会直接复用；退出客户端时只结束它自己启动的进程。
如果 8765 端口上跑的是旧版本的接口服务，客户端会提示并可以在确认后结束它、换成当前版本。
关闭窗口只是收进托盘（见上文桌面客户端一节），要退出用托盘图标上的右键菜单。
开发界面用 `corepack pnpm dev`（改动即时生效，同样会启动连接服务和接口服务）。

**方式三：发布版（免装 Python / Node）**：从 Releases 下载 `wxhook-v<版本>-win64.zip`，解压到**可写**目录（程序要在自己目录下写 `logs/`），运行 `wxhook.exe`。包里是打包好的客户端和三个命令行程序（`resources/bin/`：网关 `wxhook-server.exe`、连接器 `wxhook-gateway.exe`、环境检测 `wxhook-envcheck.exe`），客户端会自己拉起前两个。自己发布新版本：`.venv\Scripts\python.exe scripts\build_release.py`（先 PyInstaller 打三个 exe，再 electron-builder 打客户端，产出 `client/dist/wxhook-v<版本>-win64.zip`）。

## 使用示例

发送接口都是**排队异步**的：调用立即返回排队号，稍后用排队号查结果。

```powershell
curl http://127.0.0.1:8765/api/send/text `
  -H "content-type: application/json" `
  -d '{"to":"12345678@chatroom","text":"订单已收到"}'
# -> {"ok":true,"queued":true,"id":"s000001","position":1}

curl "http://127.0.0.1:8765/api/queue?id=s000001"
# -> {"ok":true,"item":{"id":"s000001","state":"sent",...}}
```

发一条群消息并 @ 某人：

```powershell
curl http://127.0.0.1:8765/api/send/text `
  -H "content-type: application/json" `
  -d '{"to":"12345678@chatroom","text":"订单已收到","at":["wxid_abcd1234"]}'
```

引用回复（`refer` 填要引用那条消息的 ID，接收事件里都有）：

```powershell
curl http://127.0.0.1:8765/api/send/quote `
  -H "content-type: application/json" `
  -d '{"to":"12345678@chatroom","text":"好的，马上发货","refer":"3245166798701234567"}'
```

把一张收到的图片保存到自己的目录：

```powershell
curl http://127.0.0.1:8765/api/image/save `
  -H "content-type: application/json" `
  -d '{"to":"12345678@chatroom","svrid":"3245166798701234567","variant":"mid","out_dir":"D:/data/pics"}'
```

把一个收到的文件保存到自己的目录（需在微信里下载过）：

```powershell
curl http://127.0.0.1:8765/api/file/save `
  -H "content-type: application/json" `
  -d '{"to":"wxid_abcd1234","svrid":"2837465192038475612","out_dir":"D:/data/files"}'
```

实时接收（WebSocket `ws://127.0.0.1:8765/ws/messages`），推送示例：

```json
{"direction":"in","username":"12345678@chatroom","is_group":true,"sender":"wxid_abcd1234",
 "type":49,"subtype":57,"kind":"quote","text":"收到，谢谢",
 "quote":{"svrid":"3245166798701234567","display_name":"客户A","content":"今天能发货吗"},
 "svrid":"2718956403327881609","create_time":1796230564}
```

```json
{"direction":"in","username":"filehelper","is_group":false,
 "type":3,"kind":"image","svrid":"1938475620193847562","create_time":1796282276,
 "image":{"aes_key":"…","cdn_big_url":"…","cdn_mid_url":"…","cdn_thumb_url":"…","md5":"…"}}
```

`username` 始终是会话 ID（私聊为对方 wxid，群聊为 `xxx@chatroom`）。`direction` 为 `out` 的除了本机界面发出的消息，也包括你在手机等其它设备发出、同步到电脑的消息。

## 命令行小工具

```
scripts\send_check.py text|file|image|quote <to> <内容>   # 发送并自动核对是否成功
scripts\image_save.py <to> <svrid> [--out 目录]           # 按需保存图片
scripts\file_save.py <to> <svrid> [--out 目录]            # 按需保存文件
scripts\ws_watch.py                                        # 实时打印推送
python -m wxhook.envcheck --json                          # 环境检测（加 --exe 指定微信安装目录）
```

## 注意事项

- 本项目只应操作**自己的微信账号**；收到的消息内容归属对方，注意隐私与合规，勿用于骚扰或批量营销。
- 微信版本升级后接口可能失效，建议锁定当前版本并关闭微信自动升级。
- 杀毒软件可能拦截与微信建立连接，首次使用建议把本项目目录加入信任区。
- 断开恢复：微信或接口服务重启后，重新执行"快速开始"的第 1、2 步即可（断开记录在 `logs\gateway_status.txt`）；用桌面客户端时重新打开客户端即可。
- 自动回复 / 定时消息 / AI 回复默认都是**关闭**的，要在界面或接口里明确打开；AI 的 API Key 和群机器人的 Webhook 地址**明文**保存在本机 `logs\automation.db`，不要把这个文件发给别人。
- 群聊里打开"回复所有人 / 回复所有群聊"后，AI 会对范围内**每一条**消息都回复，使用前先确认这是否是你想要的。

## 项目组成（面向维护者）

| 部分 | 文件 | 说明 |
|---|---|---|
| Python 包 | `wxhook/` | 数据库密钥与解密（`db.py`、`keys.py`）、消息解析、联系人、图片/文件按需保存、网关客户端、发送队列、环境检测（`envcheck.py`）、HTTP 服务 |
| 自动化引擎 | `wxhook/automation/` | 设置存储、最近消息、自动回复（关键词 / AI）、定时任务、掉线通知；随接口服务启动 |
| 常驻连接服务 | `research/gateway.py` + `gateway.js` | 与微信建立连接：捕获收发消息、提供发送与按需下载能力 |
| 接口服务 | `wxhook/server.py`、`wxhook/api_automation.py` | FastAPI HTTP + WebSocket，Swagger 静态资源在 `wxhook/static/` |
| 桌面客户端 | `client/` | Electron 主进程 / 预加载 / Vue 界面；`client/build/` 是程序图标的位图（图样在 `client/src/shared/robot-icon.mjs`，改了之后 `corepack pnpm icons` 重新生成）；`client/tests/` 是单元测试和对着假网关的界面验收脚本 |
| 发布打包 | `packaging/`、`scripts/build_release.py`、`client/electron-builder.yml` | PyInstaller 打三个命令行 exe（网关 / 连接器 / 环境检测，共享一份运行时），electron-builder 打客户端目录版，一条命令组装发布 zip |
| 调试探针 | `research/` 其它脚本 | 仅维护者调试用（会让微信不稳定，勿日常使用） |
| 逆向工具 | `scripts/wxpe.py` 等 | 仅维护者用 |
| 界面原型 | `prototype/index.html` | 评审用的静态原型，客户端的视觉与交互以它为准 |

测试：`python -m pytest`（服务端）、`cd client && corepack pnpm test`（客户端）。

技术细节、当前进度与已知问题见 [STATUS.md](STATUS.md)。
