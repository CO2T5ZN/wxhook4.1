# wxhook — 微信消息收发接口

微信 Windows 版的**消息收发接口**：HTTP 发送消息、WebSocket 实时接收消息，供自己的程序（客服机器人、通知系统、对账脚本等）调用。
不模拟点击、不做屏幕识别，消息的收发都由微信自身完成，稳定性与微信一致。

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

## 命令行小工具

```
scripts\send_check.py text|file|image|quote <to> <内容>   # 发送并自动核对是否成功
scripts\image_save.py <to> <svrid> [--out 目录]           # 按需保存图片
scripts\file_save.py <to> <svrid> [--out 目录]            # 按需保存文件
scripts\ws_watch.py                                        # 实时打印推送
```

## 注意事项

- 本项目只应操作**自己的微信账号**；收到的消息内容归属对方，注意隐私与合规，勿用于骚扰或批量营销。
- 微信版本升级后接口可能失效，建议锁定当前版本并关闭微信自动升级。
- 杀毒软件可能拦截与微信建立连接，首次使用建议把本项目目录加入信任区。
- 断开恢复：微信或接口服务重启后，重新执行"快速开始"的第 1、2 步即可（断开记录在 `logs\gateway_status.txt`）。

## 项目组成（面向维护者）

| 部分 | 文件 | 说明 |
|---|---|---|
| Python 包 | `wxhook/` | 数据库解密、消息解析、联系人、图片/文件按需保存、网关客户端、HTTP 服务 |
| 常驻连接服务 | `research/gateway.py` + `gateway.js` | 与微信建立连接：捕获收发消息、提供发送与按需下载能力 |
| 接口服务 | `wxhook/server.py` | FastAPI HTTP + WebSocket |
| 调试探针 | `research/` 其它脚本 | 仅维护者调试用（会让微信不稳定，勿日常使用） |
| C++ 版连接服务 | `core/` | 规划中：替代当前方案 |
| 逆向工具 | `scripts/wxpe.py` 等 | 仅维护者用 |

技术细节、当前进度与已知问题见 [STATUS.md](STATUS.md)。
