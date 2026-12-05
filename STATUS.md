# wxhook 工作状态（会话 #2 存档，2026-12-03 15:25）

> 目标：微信 Windows **4.1.12.55** 纯 hook（注入 + inline hook）收发消息，Python 侧 HTTP + WebSocket。不做 RPA / OCR。
> 会话 #1（12-01 夜，无人值守）：工具链、数据库密钥/解密、私聊文本发送。会话 #2（12-02 晚，用户在场）：崩溃根因收敛、接收路径打通、实时推送验证、**图片/文件发送打通、引用回复打通（22:45）**。

## 一、结论速览

| 功能 | 状态 | 说明 |
|---|---|---|
| (a) 获取联系人 | ✅ | 22/23 库密钥；`GET /api/contacts`、`/api/chatrooms` |
| (b) 实时监听消息 | ✅ **已验证** | hook `AddMessageListToDBForSync`，来消息毫秒级推送到 `WS /ws/messages`；手机发的文本/图片/引用/@ 与真实来消息均实测通过 |
| (c) 私聊/群聊 + 发言人 | ✅ | `is_group`、`sender`；群消息用 `MessageInfo+0x58` 实际发言人 |
| (d) @ 与引用识别 | ✅ **已验证** | 来消息：`at_users`、`quote{svrid,display_name,content,…}` 实测通过 |
| (e) 图片 CDN 地址 | ✅ **已验证** | 来消息实测拿到 `cdn_mid_url / cdn_thumb_url / aes_key / encry_ver / md5 / length / 宽高`（HD 的 `cdnbigimgurl` 要等上传完成才出现在 msgsource） |
| 本机发出的消息捕获 | ✅ **已验证** | `ProcessOne` 捕获；电脑端发的图片（md5 + msgsource）/ 文件（appmsg XML）/ 引用（quote 字段）/ @（atlist）实测通过 |
| 发送文本（私聊 / 群聊）/ @ | ✅ **已验证** | HTTP → hook 发送，库内 `status=2` + 服务器 ID；群 @ 的 `<atuserlist>` 正确。昨晚的"群发崩溃"是重型 hook 造成的 |
| 发送文件（私聊 / 群聊） | ✅ **已验证** | `POST /api/send/file`。hook 只构造"基类消息对象（类型 49/6 + 本地路径 + 文件名 + 大小）"，**上传 CDN、生成 appmsg XML 都由微信自己的流水线完成**。实测：文件传输助手 + 测试群，含中文文件名；库内 `status=2`、服务器 ID、`attach_id=@cdn_…` |
| 发送图片（私聊 / 群聊） | ✅ **已验证** | `POST /api/send/image`。图片类对象（类型 3 + 本地路径 + 文件名 + 大小），微信流水线自己处理缩略/压缩/上传；库内 `status=2`、服务器 ID、`<img … cdnbigimgurl=…>` |
| 接收图片保存到目录 | ✅ **已验证（已缓存的部分）** | 23:20–23:30：`POST /api/image/save {to, svrid}` → `images/<会话>/<svrid>_<变体>.<扩展名>`，高清 / 中图 / 缩略图齐全；两个测试会话缓存里全部 297 个 `.dat` 都能解出合法图片。**待确认**：微信是否会在不打开会话的情况下自动下载收到的图片（需要手机发图实验）；别人发来的图片走 RecvForSync 路径，也待一次真实样本 |
| 引用图片 / 引用文件的回复 | ✅ **已验证** | 23:45 探针、23:47 正式网关 + HTTP：引用图片（被引用类型 3）和引用文件（49/6）各发数条，库内 `status=2`，`<refermsg>` 的 content / createtime / displayname / fromusr / svrid / msgsource / type / chatusr 与界面发的逐字段一致。**不需要构造界面对象里那两个媒体子对象**（见 3.3）。边界：被引用的消息本身是引用消息（49/57）时微信走另一分支，`<refermsg>` 没有 content |
| 发送引用回复 | ✅ **已验证** | `POST /api/send/quote`，`refer` 只需 svrid（自动查本地库）。22:45 探针首发成功；22:53 正式网关 + HTTP 回归：测试群、文件传输助手各一条，库内 `status=2`、服务器 ID、`<refermsg>` 的 svrid/发言人/正文/时间/msgsource 全部正确，WS 推送带 `quote` 字段。此前两次崩溃的根因见 3.4（引用快照未启用 / 缺被引用消息的 MessageInfo） |

六项需求（联系人 / 实时监听 / 私聊群聊与发言人 / @ 与引用 / 图片 CDN / 发送图片·文件·引用·@）全部完成并经数据库核对；界面上是否显示正常还等用户肉眼确认。
用户追加的需求"接收图片 → 保存到目录 → 返回物理路径"已实现（见 3.6）。

## 二、运行方式

```powershell
# 0) 微信普通启动并登录（不要用 Frida spawn），确认主进程 PID（最早启动且加载 Weixin.dll 的那个）
# 1) 网关（attach；3 个功能 hook + 数据库密钥 hook）
.venv\Scripts\python.exe research\gateway.py attach:<pid>
# 2) HTTP + WebSocket 服务
.venv\Scripts\python.exe -m wxhook.server            # http://127.0.0.1:8765
# 3) 实时看效果
.venv\Scripts\python.exe scripts\ws_watch.py
#     POST /api/send/text  {"to","text","at":[wxid...],"allow_group":true}
#     POST /api/send/file  {"to","path":"D:/dir/文件.pdf","name":"可选显示名"}      本地文件
#     POST /api/send/image {"to","path":"D:/dir/a.png"}                            本地图片
#     POST /api/send/quote {"to","text":"回复","refer":"<被引用消息 svrid>"}           refer 也可以是 WS 事件字典
#     WS   /ws/messages
# 发送并核对（只打印目标会话）：python scripts\send_check.py text|file|image <to> <文本|路径>
#                                python scripts\send_check.py quote <to> <回复正文> <svrid>
# 只构造不发送、打印对象字段：    python scripts\media_check.py file|image|text <路径|文本>
```

- 目标：`D:\Program Files\Tencent\Weixin\4.1.12.55\Weixin.dll`（SHA256 `7ad9753d…befb1`，`.text` RVA = 文件偏移 + 0xC00）。备份副本 `backup\Weixin_4.1.12.55\`。两处的升级器都已改名禁用（`scripts\restore_updater.cmd` 恢复）。
- 崩溃后重启：微信**有时**会自己重启并自动登录（几秒内，新版进程主窗口 851×746 出现），但今晚两次引用崩溃（22:36、22:40，流水线里的访问违例）都**没有**自动重启——先等 40 秒再决定是否手动启动，否则会多开一个停在登录框的实例。需要手动时：`Start-Process 'D:\Program Files\Tencent\Weixin\Weixin.exe'`（今晚两次都是这样启动，直接自动登录，没出现登录框）；若出现登录窗口 294×387，用 `scripts\click_real.ps1 -Hwnd <hwnd> -X 148 -Y 296 -DoClick`（该点被别的窗口挡住时脚本会拒绝点击）。
- 微信崩溃后网关会自动退出（`logs\gateway_status.txt` 记录 detached 原因：访问违例后约 11 秒出现 `process-terminated`），重启微信后重新 attach 即可。
- 调试工具：`research\livetrace.js`（`WXHOOK_JS=livetrace.js` 启动，hook 可运行时开关 `research\sethooks.py`，重型转储用 `scripts\deepview.py` 看）、`research\uimap.js`（界面发送链冷探针，`scripts\uimap_view.py` 看）、`research\quotebuild.js`（引用探针：抓界面引用模板 `scripts\quote_template.py`；从零构造 `scripts\quote_build.py`；带异常回溯）、`scripts\callwalk.py`（调用图 `info/up/down`）、`scripts\demo_samples.py`（离线演示库内真实样本）、`scripts\thread_stacks.py <pid>`。

## 三、关键技术发现

### 3.1 数据库密钥与解密（已验证）
- hook `aesni_set_encrypt_key`（`+0x570FA20`，rcx=32 字节页密钥，edx=0x100）。密钥跨重启不变（会话 #2 开机后直接可用）。登录那一刻全库派生；内存中加掩码不可扫描。
- SQLCipher4：HMAC 密钥 = PBKDF2(key, salt^0x3a, 2, **32** 字节)；第 1 页 HMAC 覆盖 `page[16:4032]`，其余页 `[0:4032]`。
- **解密镜像头部保留区必须保持 80**（昨晚写成 0 → 带溢出页的大行读取报 `malformed`）。现在 `integrity_check` 通过。
- 一致性快照：`db.snapshot()`（WAL→主文件→WAL，两次 WAL 相同才算一致）。
- **已知限制**：`message_0.db-wal` 的帧头 salt 与 WAL 头 salt 不一致（帧是上一代、头是下一代），`decrypt_db_bytes` 一帧都不会应用 → 只能看到**已检查点**的数据（微信约每 1000 页写做一次检查点，空闲时可能滞后较久）。不影响 hook 实时路径。
- 库格式：文本明文；非文本的 `message_content`/`source` 为 zstd（`WCDB_CT_*=4`）。`message_0.db` 表 `Msg_<md5(username)>`；发言人经 `Name2Id(rowid=real_sender_id)`。

### 3.2 消息对象布局（4.1.12.55，均已按行为核对）
```
wrapper  (vt 0x905B2E8)   +0x08 {消息对象*, ctrl}   +0x18 {MessageInfo*, ctrl}   +0x38 std::string 会话id

消息类层次（同一基类，工厂都是 make_shared：rcx=出参 shared_ptr{obj,ctrl}，返回 rax=rcx）
  基类 Message  vt 0x89A6FC8  对象 0x758（分配 0x768）  工厂 0x2C273E0  ← 界面发"文件"用的就是基类实例
     +0xB0 std::string 会话     +0xD0 媒体标志(界面发图片/文件时置 1，文本为 0)
     +0x118 u32 类型  +0x11C u32 子类型     +0x120 std::wstring 本地完整路径（正斜杠）
     +0x1A8 std::string 文件名（UTF-8）     +0x1C8 u64 文件大小      +0x6F8 客户端消息 GUID（构造时生成）
  TextMessage   vt 0x89A6E38  对象 0x798（分配 0x7A8）  工厂 0x6CE900  构造 0x738E90   = 基类 + 0x758 正文 + 0x778 @列表
  ImageMessage  vt 0x8C2BD28  对象 0x7E8（分配 0x7F8）  工厂 0x1CB1370  构造 0x1A13C00   = 基类 + 尾部 0x90 字节（保持构造默认值）
     类型 +0x118 = 3，其余同基类
  基类构造 0x738F90（this, GUID字符串*)；基类析构 0x739F60；基类拷贝构造 0x73A5F0；"按类型复制消息" 0x2ADEF00（← 0x2AD9CC0）
  其它派生类（虚表 → 构造）：0x8A52D28→0xB998B0、0x8C2BE68→0x1A14BA0、0x8C73D40→0x1A0E8C0、0x8C2BFA8→0x1A165C0、0x8ED1D38→0x2B3DD00、0x8F45F78→0x2F31D80、0x9615878→0x6890970

TextMessage 的引用部分 = 基类里的嵌套结构 N（+0x1F0，构造时清零），由两个 optional 组成（22:45 起按界面对象 + 实现验证）
   A（N+0x00 = +0x1F0，启用标志 +0x240）：+0x1F0 被引用会话   +0x210 u64{低 32 = 创建秒, 高 32 = local_id}   +0x218 创建毫秒   +0x220 字符串 uuid
   B（N+0x58 = +0x248，引用快照，多态，虚表 0x88F4F68，启用标志 +0x688；未启用时 +0x248 处为 0，流水线按虚表调用即崩溃）
     B+0x08 {u32 类型, u32 子类型}   B+0x10 发言人   B+0x30 会话   B+0x50 发言人(重复)   B+0x70 会话(重复)
     B+0x90 u64{低 32 = 0x64, 高 32 = local_id}   B+0xB8 被引用 svrid   B+0xC8 创建毫秒   B+0xD0 创建秒   B+0xD4 u32 = 2
     B+0xE0 被引用正文   B+0x100 被引用 msgsource   B+0x1A8 标题（媒体）   B+0x1F0 同虚表的内嵌对象   B+0x2D0 显示名   B+0x330 微信号别名
     B+0x2A0 / +0x2B0 共享指针（= +0x4E8 / +0x4F8）：只在媒体引用分支被读取（文件信息对象 vt 0x8A24E58；3 字符串 + 2 共享指针的类，控制块 vt 0x8A25A28）
     B+0x2C0/+0x2C8 shared_ptr<MessageInfo>（= +0x508/+0x510）：流水线无条件使用，为空即崩溃 —— 文本引用也必须构造
     B+0x3D0 / +0x410（= +0x618/+0x658）两个向量（各 8×16 字节）：随默认 B 一起来，不用管
   访问器：0x25B2F70(N) → B*（未启用时返回静态默认 B 0xB312E30）；0x25B2F30(N, 默认B) → 启用 B 并重建 A；0x25B2F20(msg) = "B 未启用？"
   界面的引用设置函数 0x3C84B30（由文本构造 0x21CD7D0 调用）用 0x25B2F30 拷被引用消息的 B；B 的拷贝构造 0x19FA60、移动构造 0x17CF630
   引用回复此时正文是回复文本，appmsg XML 由流水线稍后生成；库里的 <displayname> 为空（界面发的引用也是空，属正常）
MediaMessage (vt 0x8C65288)  +0x1F8 appmsg XML(文件)  +0x218 msgsource  +0x2C0 文件名  +0x300 md5   （流水线里由图片/文件对象转换而来）
MessageInfo (vt 0x88F5F18, 0x2E0 字节，按值放在 vector 里)
   +0x0C u32 类型  +0x10 u32 子类型   +0x18 发送人  +0x38 会话  +0x58 实际发言人
   +0x148 svrid  +0x150 创建时间ms  +0x160 创建时间s  +0x164 是否本机发送  +0x168 status(1 发送中/2 本机已发/3 同步到)
   +0x180 正文  +0x1C0 msgsource          ← 同步路径（接收）上这条记录自包含
```
- 共享指针控制块在对象前面 0x10 字节：文本 `0x89A6DA8`、图片 `0x8C2BC98`、基类 `0x8C2C058`（昨晚把文本的控制块虚表误当成 TextMessage 的虚表）。对象 +0x08 = 指向自身的 weak_ptr（工厂自动填）。
- MSVC 字符串布局：`std::string` {16 字节 buf|ptr, len, cap}，内联 cap=0xF，堆串 cap ≡ 15 mod 16；`std::wstring` 内联 8 个 wchar、cap=7，堆串按 8 个 wchar 对齐、cap ≡ 7 mod 8。

### 3.3 发送链与捕获点
```
本机发送（界面）：所有类型都走同一条链 ——
   UI … → 0x1B7C9A0 → 0x3C55FD0 → 0x3C57790 → 0x3C57CD0 → 0x3C593C0 → 0x3C5B2A0（调文本列表工厂 0x1950F50）
      → 0x197BEA0 → 0x197C130（加锁；用 create_param2 0xE960 现场构造 params）→ send_message 0x197CD40(listObj, params)
      → 流水线（上传 CDN、生成 XML、写库）→ ProcessOne 0x1787280
   （之前"图片/文件不经过 send_message"的判断是错的：uimap 探针实测图片、文件、引用、文本的调用栈完全相同）
   文本消息对象由 0x1B7C9A0 → 0x21CD7D0 → 0x3C89AE0 → 文本工厂 0x6CE900 创建；图片/文件对象的界面创建点经函数指针分发，静态调用图里不可达
   ProcessOne: r8 是栈上的 {wrapper*, ctrl}，[r8] = wrapper
接收：同步线程 → 任务 → AddMessageListToDBForSync 0x37C7860(this, ?, vector<MessageInfo>*, ?)   r8 = 向量
   向量元素 0x2E0 字节、首 qword 为虚表 0x88F5F18
```
- **通用发送配方（文本 / 文件 / 图片 / 引用、私聊 / 群聊全部实测通过）**：
  工厂建对象（文本 `0x6CE900` / 基类 `0x2C273E0` / 图片 `0x1CB1370`）→ 按界面布局填字段 → 列表工厂 `0x1950F50(0, fnobj, &vec, 1)` → `create_param2 0xE960(params, A, B, C, buf, empty)`（A/B 无状态回调，虚表 `0x942BD48/0x942BC88`，+0x38=self）→ `send_message 0x197CD40`。缓冲区用微信 `operator new 0x6F54F1C`，不释放。
  - 文本：+0xB0 会话、+0x118=1、+0x758 正文、+0x778 @列表
  - 文件：+0xB0 会话、+0x118=49、+0x11C=6、+0x120 路径(wstring)、+0x1A8 文件名、+0x1C8 大小、+0xD0=1
  - 图片：同文件，+0x118=3
  - 引用：同文本（工厂 0x6CE900），+0x118=49、+0x11C=57、+0x758 回复正文，再填引用快照（`fillQuote`）。文本 / 图片 / 文件通用：
      ① `0x25B2F70(N)` 取默认 B → `0x25B2F30(N, 默认B)` 启用 optional B（虚表 0x88F4F68）并重建 A；
      ② 填 A（会话、{local_id<<32 | create_s}、create_ms）和 B（类型、发言人、会话 ×2、0x64|local_id<<32、svrid、创建毫秒/秒、正文、msgsource、显示名、别名）；
      ③ B+0x2C0 放手工 make_shared 的 MessageInfo：分配 0x2F0 → 控制块 {vt 0x88F5E88, uses=1, weaks=1} → 清零 → 构造 `0xA46950` → 填类型/发言人/会话/svrid/创建毫秒/创建秒/status=2/正文/msgsource（照 0xAD2323 处的原生序列）；
      ④ 列表工厂 → create_param2 → send_message（与文本完全相同）。
  - 用 `scripts\media_check.py` 可把 hook 构造的对象与界面对象逐 qword 对比：除路径/文件名长度、文件大小外完全一致。
  - `sendobj` RPC：`{kind: text|file|image|quote, to, text?, at?, path?, name?, size?, type?, subtype?, refer?, fields: [[偏移, s|w|u32|u64, 值]], dry?}`
    `refer` = `{sender, chat, type, subtype, svrid, create_s, create_ms, local_id, content, source(msgsource), name, alias, title, uuid}`（必须有 svrid 和 sender；`client.send_quote` 传 svrid 时自动查库补齐）
    - 引用图片：refer.type=3，content = 该消息的原始 XML（`<?xml …?><msg><img …/></msg>`），只放 MessageInfo（+0x180），B+0xE0 留空（与界面一致），title 空。
    - 引用文件：refer.type=49 / subtype=6，content = 原始 appmsg XML，B+0xE0 和 MessageInfo 都放，B+0x1A8 = 文件名。
    - 界面对象在 B+0x2A0（文件信息对象，vt 0x8A24E58 文件 / 0x8A24D08 图片，构造 0xA6A600 / 0xA6A0E0 ← 0xA62AF0，≥0x5B8 字节）和 B+0x2B0（非多态类 X：3 个 string + 2 个 shared_ptr…，控制块 vt 0x8A25A28，工厂 0xA5E240）还挂着两个子对象，MessageInfo +0x280/+0x290 持有同样的共享指针。**hook 发送时留空即可**：流水线分类器 0x38C91A0 只用 `__RTDynamicCast`（0xA2F350）探测 +0x2A0、对 +0x2B0 做空判断，图片 / 文件类型都不命中媒体分支，走和文本一样的 GetMessageInfo(0xA66580) → 0xA65F40 路径，`<refermsg>` 的内容取自 MessageInfo。界面对象的 MessageInfo 还带 +0x158 {type, subtype}、+0x160=3、+0x164=创建秒、+0x168=2，hook 没填也正常。

### 3.4 崩溃教训（最重要）
- **hook 多 + 回调重 → 微信在流水线里崩溃**（表现为调用空指针/跳到堆地址，即无关对象的虚表被破坏；事件日志 `0xc0000005`，出错模块 unknown）。
  - 崩溃过的配置：16 个 hook（含回溯/深度转储）+ 界面发引用；16 个 hook（含接收路径参数探测）+ 一条来消息；昨晚 15 个轻量 hook + hook 发群文本。
  - 稳定配置：仅 `send_message`；7 个无回溯深度 hook；**生产 2 个功能 hook**（自发文本/文件/图片、手机发文本/图片/引用/@、真实来消息全过）；uimap 的 5 个冷 hook（只在每次发送调用一次的函数上，`send_message`/`ProcessOne` 上带转储）界面发图片/文件/引用全过。
  - 排除项：入口指令重定位（22 个函数全查过，无外部跳入）、栈溢出（流水线线程栈 3 MB）、静态分析无异常。
  - 结论：生产网关只保留极简 hook，回调里**不做调用栈回溯、不做试探性解引用、不读对象以外的内存**；调试用的重型探针只在有人盯着时用。
- 不要用 Frida spawn 模式；网关命令文件 `logs\gateway_cmd.jsonl` 只能追加（网关已改为按字节读完整行）。
- **hook 发引用的两次崩溃（已定位并解决）**：之前记成"进程主动终止"（无 WER 记录、看不到异常），实际是流水线里的**访问违例**，约 11 秒后进程才退出，而且这两次都**没有自动重启**：
  1) 只填了 B 的字段、没启用 optional B（+0x248 处虚表为 0）→ 流水线按空虚表调用 → 崩溃；
  2) 用 `ensureB` 启用后仍崩溃：在探针里挂 `Process.setExceptionHandler` 记录 type/地址/rip/内存操作/寄存器 + `Thread.backtrace(ACCURATE)`，抓到
     `ProcessOne → 0x38A8240 → 0x57F9F70 → 0x2387950 → 0x38C91A0 → 0xA66580（取 B+0x2C0）→ 0xA65F40 → IsChatroom 0xBA4590` 读 `[rcx+0x10]`（rcx=0x18，即空指针 +0x10）
     → B+0x2C0 的 MessageInfo 为空。补上手工构造的 MessageInfo 后 22:45 成功。
  教训：看不到异常 ≠ 主动退出；先用探针挂异常处理器抓回溯，再决定方向（比挂 TerminateProcess 猜测有效得多）。生产网关不挂异常处理器。

### 3.5 图片缓存（.dat）解密与保存（23:30 验证）
- 缓存位置：`<数据目录>\msgttach\<md5(会话 id)>\<yyyy-mm>\Img\<name>.dat`，一张图最多三个变体：`<name>.dat`（中图）、`<name>_h.dat`（高清/原图）、`<name>_t.dat`（缩略图）。
- `<name>`（32 个十六进制字符）是每条消息一个，存在消息库该行的 `packed_info_data` 里（protobuf：字段 3 → 字段 4；已下载的还带字段 1 缩略图宽、字段 2 中图宽）。发送链路的消息对象在 `+0x300` 也带这个名字。同一张图重复发送时微信直接复制已有缓存文件（mtime 保持原样）。
- V2 格式（`0xA7E640` 解析头）：`07 08 56 32 08 07` + u32 aes_size(0x400) + u32 xor_size + 1 字节填充；正文 = AES-128-ECB 密文（长 (aes_size&~15)+16，PKCS7 整块也补一整块）+ xor_size 字节单字节 XOR。`0x48A55B0` 做 AES（表实现 `0x6F944A0`/`0x7022B80`，不是 AES-NI）。
- 密钥（账号级）：`0xA7EC10(out, version)` 取密钥串 → version 2 时经 `0x42010`（`[0xB2EBA50]` 的 `vt[0x60]` → `[reg+0x68]` 账号对象）调 `0x33D040`：账号对象 `+0x278` 的 std::string 逐字节异或内置常量 `9010ccace2977c8e33729d474ca432badf5e6a3a104a162c419be4c2a99b1001`，得到 32 个十六进制字符，**前 16 个就是 AES 密钥**。XOR 字节 = 账号对象 `+0x40` 的 dword 低 8 位（`vt[0x10]`→`0x33C660`，`0x33CE30` 取第一个非零字节）。V1（无签名的旧缓存）固定密钥串 `cfcd208495d565ef66e7dff9f98764da`。
- 网关 RPC `imgkey()` 只读内存取出这两样（不调用微信函数），`wxhook/images.py` 缓存在 `logs/imgkey.json`（**敏感**）。解密结果用已知 PNG 逐字节比对过。
- 格式：高清 jpg/png，缩略图 jpg，中图 2/3 是 `wxgf`（42 字节头 + HEVC 裸流，`00 00 00 01` 起始码）：PyAV（`av`）按 hevc 解第一帧 → jpg。
- 时序：新消息写库到解密副本可见约 15–20 秒；`MessageStore.refresh()` 按库文件大小/mtime 判断是否需要重新解密（第二次查同样的库 0 秒）。
- 接口：`client.save_image(to, svrid, variant="best|hd|mid|thumb|all", wait)`、`POST /api/image/save`、`GET /api/image`、WS 追加 `{"type":"image", svrid, path, ...}`（失败带 `error`）；命令行 `scripts\image_save.py`。

- 实验结论（12-03 00:05，手机往测试群发图、电脑停在别的会话）：**收到图片时微信只自动下载缩略图**（`_t.dat`，当秒落地）；中图 `.dat` 要等界面打开图片才下（`ImageTemp\<localid>_<create>_mid_temp_convert` → `Img\<name>.dat`，`Bubble\<name>_b.dat`），高清 `_h.dat` 点开一次也未必下。相同图片重复出现时微信用**硬链接**复用缓存文件（mtime 与原文件相同、只读属性，`db_storage\hardlink\hardlink.db`）。
- **补发下载实测（12-03 14:27–14:31 四轮，`ImgTask` hook 里同线程补发）**：
  - level 语义：**1 = 缩略图级别**（收图时微信已自己下过，单独请求是空跑：任务创建/跑完/无文件，14:27、14:30 两轮干净）；**2 = 中图**（每轮都成功：请求后 0.02 秒 `Img\<name>.dat` 落地 + `Bubble\_b.dat` 生成，14:31 单独 level 2 也落地 49 KB 中图）。
  - **level 2 任务必崩**（01:21 / 14:13 / 14:31 三次，中图落地后约 0.3–11 秒）：14:31 的转储显示任务异步后处理在 `0x503BBF0` 的比较器里对 shared_ptr 对象做虚调用（`vt+0x60/0x68`），vtable 是垃圾值——收图路径的 MessageInfo 缺界面路径才有的子对象（界面先用 `0xA66580` 从完整 wrapper 构建）。01:21/02:03 是堆损坏 0xC0000374，其中 `Memory.alloc` 的 opts 被 GC 是原因之一（已改微信堆 + 永不释放），但换了之后仍 AV，说明缺字段是主因。
  - **解决方案（15:09 探针验证、15:17 正式网关验证通过）**：构建 wrapper（`0x17BAD10(out_vec, &talker, &vector<MessageInfo>)`，内部造好**完整 MessageInfo 放 wrapper+0x2C0**——`0xA66580(&out_sp, wrapper)` 只是把那个 shared_ptr 拷出来，缺的 +0x280 图片子对象（虚表 0x8A24D08）就是它补的）→ 用完整对象发 level 2 请求。中图 0.03 秒落地 + 气泡图生成，微信长期健康。生产实现：`gateway.js` 的 `buildFullSp` + ImgTask onLeave 里一气呵成；构建用到的中间对象全走微信堆、永不释放。返回的任务句柄也不释放（引用计数 shellcode 在此 Frida 上不可执行；泄漏一个任务对象无害）。
  - **15:42 又崩一次（已修）**：用户浏览带图片的会话时，微信自己会发 level=2/3、scene=0xC8/100/260 的正常下载；hook 对每条图片消息都注入 level 2，与原生下载并发竞争 → 崩。修法：只注入收图路径（level=1 且 scene=0），界面自己的下载一律不动。
  - **16:42 复验通过（用户确认）**：收图补发正常（新图 22 KB 中图落地）；同时浏览图片会话，微信原生批量下载 5 张旧图中图，不再冲突崩溃。
  - **文件消息同理（12-03 17:10）**：接收默认不落盘（事件带文件名/大小/CDN）。按需 `POST /api/file/save {to, svrid, out_dir?}`：定位微信文件缓存 `msgile\<年-月>\`（明文，不加密）里已下载的文件，拷到指定目录返回路径；原始文件名 + 重名自动 (N)；缓存没有 → 404（提示界面点一次下载）。`wxhook/files.py` + `client.fetch_file` + `scripts/file_save.py`。
  - **发送队列与限速（12-03 17:40 上线）**：所有发送（text/file/image/quote，HTTP 与 Python 客户端）不再直发，进入 `wxhook/sendqueue.py` 的全局 FIFO 队列，单派发线程逐条发送。限速：与上一条同会话随机 1~2 秒、跨会话随机 3~4 秒，间隔从上一条发送完成时刻起算，每条入队后只摇一次随机数（避免轮询重摇）；队列第一条立即发。HTTP 返回 `{"id","position"}`，`GET /api/queue[?id=]` 查状态（queued/running/sent/failed+error）；失败不重试、不影响后续。CLI `send_check.py` 也走队列（其 6 秒核对窗口足够）。已知行为：队列为空且限速窗口已过时，新消息立即发（不追溯延迟）。实测：同会话两条间隔 1.7 秒、三条全部入库（filehelper 2 条 + 测试群 1 条）。
  - **队列持久化（12-05 上线）**：server 进程（`GatewayClient(persist_queue=True)`）的条目与状态变化实时镜像到 `logs/send_queue.db`（SQLite，WAL；表结构见 `sendqueue.py` 的 `_SCHEMA`），`GatewayClient.queue()` 里 `restore()` 接回上次没发完的条目。语义：`queued` 按原顺序继续发；`running`（上次退出时正发到一半）结果未知，**不自动重发**，标 `failed` 并在 error 里写明（`interrupted: …`），要重发由调用方重新入队；重启前的条目仍可 `GET /api/queue?id=` 查到（内存里没有就回查库）；流水号接续不撞主键。只有 server 落盘，脚本 / `send_check.py` 用内存队列不碰库。**同一时间只允许一个进程持有队列库**（`send_queue.db.lock` 上 1 字节区间锁，持有者退出时系统自动释放）：第二个 server 的发送与 `/api/queue` 返回 503 并提示按端口查 PID——即"新旧两个 server 同时听 8765"的防护，避免两个进程各把积压消息发一遍。实测：25 个测试通过（含子进程强杀恢复、独占锁）；真实 `GatewayClient` 双进程验证（底层 `call` 换成假实现，未发真实消息）——A 进程第 2 条发送途中 `os._exit`，B 进程 restore 后第 3 条自动发出、第 2 条标 failed、无重发，新入队流水号接续到 s000004；独立端口的真实 server 双实例验证 503 → 持有者退出后接管。
  - **对外语义（12-03 16:55 定稿）**：收到图片默认**不落盘**（WS 消息事件带 CDN 信息）；网关自动补发的中图只填微信内部缓存。按需保存 `POST /api/image/save {to, svrid, variant?, wait?, out_dir?}`：给 `out_dir` 直接存那个目录（不套会话子目录，文件名 `<svrid>_<变体>.<扩展名>`），不给存 `images/<会话>/`。自动落盘改为 opt-in：`POST /api/image/config {autosave: true}`（`IMAGE_AUTOSAVE` 默认 False，WS 工作线程只在开启时入队）。
  - 运维教训：venv 的 python.exe 是跳板，任务管理器里每个服务显示为两个进程（父子），不是重复实例；但 Windows 允许同一端口重复绑定，杀旧进程要用 taskkill //F 并以 netstat 核实只有一个 LISTENING——本机曾新旧两个 server 同时听 8765，请求随机落到旧代码（out_dir 时灵时不灵的真凶）。
  - 教训汇总：`opts` 是 `{int32; std::wstring; std::wstring}`（0x48 字节，内联 cap 7，构造 0x97E20），按窄字符串填必崩；收图路径对象不能直接发 level 2（缺子对象必崩）；同一条消息同时发两个任务（1+2）也是崩溃形态；`Memory.protect`+`writeByteArray` 生成的 shellcode 页不可执行（要 `Memory.patchCode`）。

### 3.6 下载触发链路（12-03 00:00–00:30 静态分析 + 界面点击抓栈，**补发请求尚未实测**）
- 所有图片/文件下载任务都由 `MessageManager::0x1790D00(this, &out_task, &shared_ptr<MessageInfo>, level, scene, &opts)` 创建：按消息类型分派 `0x390C5B0`（类型谓词 `0xA9EDB0` 读 `MessageInfo+0x0C`：3 图片 / 13 视频 / 39）→ 图片任务信息 `0x390CDD0`（需要 `MessageInfo+0x280` 的图片信息对象，`__RTDynamicCast` 到 `0xABA8A90`；空则返回空任务）→ `0x390D010` → `make_shared` `0x390F310` → 任务类 `kernel::manager::MessageImageResourceDownloadTask`（构造 `0x58554F0`，虚表 `0x93FC328`，执行体 `0x39070A0`）→ Mars CDN `StartC2CDownload 0x2430B50`。
- 界面点开图片：`kernel::service::ImageMessageLoadImageStrategy`（虚表 `0x907DC80`）`0x3A20C40` → `0x1790C10(manager, &out, wrapper, level, 0xC8, &opts)` → `0x1790D00`；**level 1 = 中图，2 = 高清**，`scene 0xC8`，`opts = {int 1, "", "", 0}`（0x50 字节）。`0x17B1000(&unused, &task)` 只返回任务结果状态指针，不负责运行（任务创建后自己跑）。收到时的缩略图走 `predownload_tasks 0x2A9A690`（scene `0x190`）。
- **管理器对象与线程上下文绑定**：`manager = 0x6CEA20(0x339480(0x42010()))`（`0x42010` 返回 `[0xB2EBA50]` 账号对象，`0x339480` 取 `+0x28` 的服务，`0x6CEA20` 按"当前线程执行器"取/建管理器）。`0x6CEA20 → 0x44DDB0` 读线程局部存储 `gs:[0x58]`（槽号 `[0xB2ED690]`，对象 `+0x1F0`），在 Frida 线程上为空 → `[0+0x388]` 访问违例（Frida 能接住，微信不崩）。**结论：下载请求必须在微信自己的线程上发。**
- 方案：生产网关第 3 个功能 hook `ImgTask`（`0x1790D00`，冷函数）：onEnter 记 `rcx`（管理器）、`r8`（`&sp<MessageInfo>`）、类型/发送标志；onLeave（仍是那条流水线线程）给同一条消息再调一次 `0x1790D00(manager, &out, sp, IMG.auto, 0xC8, &opts{1,"","",0})`，然后释放 `out` 的引用（`lock dec [ctrl+8]`，归零走 `vt[0]`/弱引用 `vt[8]`）。`IMG.auto`：0 不补发 / 1 中图 / 2 高清；RPC `imgcfg({auto, chats, verbose})`，HTTP `GET/POST /api/image/config {auto}`；`chats` 非空时只对这些会话补发（调试用）。
- 按服务器 ID 取消息（以后要给"旧图片"补下载时用）：`0x1757A70(manager, &result(0x2E8，先填 0xAA), &talker, svrid, 0)` → `result` 前 0x2E0 字节是 `MessageInfo`，`+0x2E0` 为找到标志；用完 `0x1BE520(&result)` 析构。拷贝构造 `0x153DCB0`。`0x17B12C0` 是"取被引用消息"的 shared_ptr 版本。
- 探针：`research/dlreq.js`（hook `0x1790D00`，持有测试会话图片的 `shared_ptr<MessageInfo>`，`req` / `config{auto,chain}` / `evalCode`），`research/dltrace.js`（`StartC2CDownload` 参数与回溯）；调试小工具 `scripts/rpc.py eval|evalfile|call`。

### 3.7 WS 事件字段
`direction(in/out) username is_group sender type subtype kind text at_users at_all at_me quote{svrid,from_user,chat_user,display_name,content,create_time,type} image{cdn_big_url,cdn_mid_url,cdn_thumb_url,cdn_big_url_pd,…,aes_key,encry_ver,md5,length,hd_length,width,height} file{name,size,cdn_url,aes_key,md5,ext} svrid create_time status raw_content msg_source`
本机发出的图片/文件（流水线处理前）另有：`local_path file_name file_size`；此时 `image` 为 `{local_path,file_name,size}`，`file` 为 `{name,size}`。

## 四、目录结构

```
wxhook/            Python 包：db.py（密钥/快照/解密）、messages.py（消息库读取）、contacts.py、parser.py、client.py（网关 RPC + 事件流 + send_text/send_file/send_image/send_quote）、sendqueue.py（发送队列 / 限速 / SQLite 持久化）、updateblock.py（禁用升级器）、server.py、offsets.py
research/          gateway.py + gateway.js（生产网关）、livetrace.js（调试探针）、uimap.js（界面发送链探针）、quotebuild.js（引用探针，带异常回溯）、dlreq.js / dltrace.js（图片下载探针）、sethooks.py、其它历史脚本
scripts/           ws_watch.py（实时打印 WS 推送）、send_check.py（发送并核对，含引用）、media_check.py（只构造不发送）、quote_build.py / quote_template.py（引用探针客户端）、demo_samples.py、deepview.py、
                   uimap_view.py、callwalk.py（调用图）、wxpe.py、sigport.py、thread_stacks.py、recover.ps1、click_real.ps1、list_windows.ps1
tests/             25 个测试通过（含 test_images.py、test_sendqueue.py 的持久化 / 子进程强杀恢复）
samples/           测试用的小文件（hello_wxhook.txt、wxhook_test.png、测试文件-wxhook.txt）；本机当前没有这个目录
logs/              gateway_events.jsonl（消息事件）、gateway_trace.jsonl、dbkeys*.json（**敏感**）、send_queue.db（发送队列镜像，同目录的 .lock 是进程独占锁）
work/              cache/*_plain.db（**敏感**）、callgraph.npz
```

## 五、下一步
0. ~~中图自动补发稳定化~~ **已完成（12-03 15:17）**：收到图片即自动补发中图下载，走完整 wrapper 链构建 MessageInfo 后发 level 2 请求（`gateway.js` `buildFullSp` + ImgTask onLeave）。`IMG.auto` 默认 1，`GET/POST /api/image/config {auto}` 可在线开关。
0. 按需下载（任意 svrid 的高清图）要解决"在微信线程上执行"：可挂在某个高频的微信线程函数回调里执行排队任务，或找到微信创建线程上下文的函数；`0x1757A70` 可以按 svrid 现取 `MessageInfo`（见 3.6）。
0. 界面加载消息的链路（以后要把任意一条消息加载成完整对象时用）：`GetInitialMessages 0x1988D50` / `GetPageMessages 0x198AA50` 等任务体 → 数据库查询 `0x1771D70 / 0x17725A0 / 0x1736B90 / 0x1771330`（参数各异）→ `BuildCompleteMessageWrapper 0x17BAD10(out vector<0x440 字节的完整 wrapper>, &talker, &vector<MessageInfo>)`。
1. 可选：被引用消息本身是引用消息 / 小程序 / 链接等 appmsg（49/57、49/135、49/33、49/36）时，分类器走 0x38C92F0 / 0x38C9EC0 等专门分支，产出的 `<refermsg>` 形态还没和界面对比过。
2. 小优化：`send_quote` 传 svrid 时每次都重新解密消息库（约 10 秒），可以按库文件 mtime 缓存 `MessageStore.refresh()`。本机发出的消息在 `ProcessOne` 处 `svrid` 还是 0，想要服务器 ID 得回查库。
3. 可选：本机发出的图片补 CDN 地址（后置 hook，流水线生成 `<img>` XML 之后）；修 WAL 读取（帧 salt 不匹配），让数据库回退路径看到未检查点的数据。
4. ~~把网关逻辑迁移到 C++ DLL（`core/`），脱离 Frida。~~ **已放弃（12-05）**：微信有主动 hook 防护（DR 反调试 fail-fast、OVERLAPPED pipe I/O 干扰、卸载崩），自研 hook 全部被秒杀；frida + gateway.js 是稳定基座。实测结论见第六节；完整代码留存于 feat/cpp-migration 分支。

## 六、C++ 迁移实测结论（2026-12-05，feat/cpp-migration 分支）
"下一步 4（网关迁 C++）"尝试了一天，**结论：微信 4.1.12.55 有主动 hook 防护，自研 C++ hook（MinHook/VEH/DR）均被检测后 fail-fast，已放弃**。五个实测问题与对策：
1. **MinHook detour 签名**：detour 必须用 8 参数全透传——ProcessOne/RecvForSync 真实参数个数未知（只确认 r8），4 参数 detour 调原函数丢栈参数 → 微信退出。调用方压的栈参数就在 detour 栈帧上方，8 个全覆盖且无害。
2. **DR 硬件断点反调试**：DR0-3 布上后（89~144 线程全覆盖），微信检测线程主动 `__fastfail`（ucrtbase+0x11858, 0xc0000409，注入后 32ms~数秒秒死）。frida 的 inline hook 不碰 DR 所以稳定。**结论：目标有 DR 反调试，硬件断点方案不可行。**
3. **hook 回调禁堆禁锁**：断点/回调恰在微信"持堆锁加密"路径触发，回调里 std::set/string/deque（堆分配+锁）死锁微信 → 三态 CAS 零分配捕获槽（EMPTY→WRITING→PENDING，CAS 占槽跳过非空，泵按 seq 排序消费）。
4. **OVERLAPPED pipe I/O 被干扰**：微信进程内 OVERLAPPED WriteFile"完成"但数据不进管道、完成通知也不触发（同句柄读挂起时写也挂起）；同步文件 I/O（写诊断日志）不受影响。**DLL↔宿主通信改用文件队列（gateway_cmd/result/events.jsonl，与 gateway.js/client.py 同协议），文件 I/O 100% 可靠。**
5. **DLL 永不卸载**：unload 后微信线程仍停在 trampoline/detour（崩溃模块名 `wxhook.dll_unloaded`，0xc0000005）。**注入后 DLL 常驻微信进程生命期。**
6. 其它：GetThreadContext 的 CONTEXT 需 16 对齐；异步 ReadFile/WriteFile 的传输量参数须传 NULL；wprintf/cout 与 printf 混用会致 stdout 定向冲突静默丢输出。

产物（只在 `feat/cpp-migration` 分支，不合并）：`core/`（offsets.h 布局常量、wxmem 安全读写、hooks.cpp 8 参数透传+零分配槽、send.cpp 四类发送配方+imgkey）、`injector/`、`server/`（文件协议宿主）。**若将来重启此方向：先逆向 wcprobe.dll（LoadedModule 里唯一可疑的检测模块）确认检测原理，再决定 hook 隐蔽方案。**

## 七、已知现象：API 发送后微信弹"发送失败"提示条（消息实际发送成功）
**现象**：仅通过 API（sendobj 路径）发送时，微信 UI 弹黑色半透明 toast"发送失败"（约 2 秒消失）；手动发送不弹。**消息实际发送成功**（服务器正常分配 server_id、解密库 status=2）。
**根因**：sendobj 走的是 `send_message(list, params)` 内部发送入口，params 的回调参数 C 为 0x40 空对象（无虚表，gateway.js 原始配方即如此）；发送任务完成后 UI 层取结果回调失败/缺失 → 误判"发送失败"弹 toast。DB 层（status=2 + server_id 正常）不受影响。
**修复方向**：逆向 `create_param2 (0xE960)` 的 A/B/C 三回调参数语义，补齐 C 的正确构造（或对齐界面发送路径的完整 params）。当前可忽略：消息可靠性不受影响，仅为 UI 提示误报。
