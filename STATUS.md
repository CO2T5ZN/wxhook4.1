# wxhook 工作状态（会话 #2 存档，2026-12-03 15:25）

> 目标：微信 Windows **4.1.12.55** 纯 hook（注入 + inline hook）收发消息，Python 侧 HTTP + WebSocket。不做 RPA / OCR。
> 会话 #1（12-01 夜，无人值守）：工具链、数据库密钥/解密、私聊文本发送。会话 #2（12-02 晚，用户在场）：崩溃根因收敛、接收路径打通、实时推送验证、**图片/文件发送打通、引用回复打通（22:45）**。

## 一、结论速览

| 功能 | 状态 | 说明 |
|---|---|---|
| (a) 获取联系人 | ✅ | 22/23 库密钥；`GET /api/contacts`、`/api/chatrooms` |
| (b) 实时监听消息 | ✅ **已验证** | hook `AddMessageListToDBForSync`，来消息毫秒级推送到 `WS /ws/messages`；手机发的文本/图片/引用/@ 与真实来消息均实测通过 |
| (c) 私聊/群聊 + 发言人 | ✅（12-05 修正） | `is_group`、`sender`；群消息用 `MessageInfo+0x58` 实际发言人。**12-05 发现并修正**：解析收到的消息时把 `to` 当成了会话（实际是自己），详见第八节 8.4 |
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
     （同步路径上的实测语义：+0x18 是发消息的一方、+0x38 是收消息的一方。别人发来的消息 +0x18 才是会话、+0x38 是自己；
       自己在别的设备上发出、同步过来的正相反；群消息的 +0x18 恒为群 ID、+0x58 是实际发言人。2026-12-05，107 条样本）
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
`username` 恒为会话 ID；`direction` 为 `out` 的除了本机界面发出的，也包括自己在别的设备上发出、同步过来的消息（按发出方向处理，自动回复不响应）。`GatewayClient.parse_hook_message` 负责把 hook 的 `from / to / sender / talker` 换算成这两个字段（`tests/test_hook_message.py`）。

## 四、目录结构

```
wxhook/            Python 包：db.py（密钥/快照/解密）、keys.py（密钥文件的加载与校验）、messages.py（消息库读取）、contacts.py、parser.py、client.py（网关 RPC + 事件流 + parse_hook_message + send_text/send_file/send_image/send_quote）、sendqueue.py（发送队列 / 限速 / SQLite 持久化）、updateblock.py（禁用升级器）、envcheck.py（环境检测）、server.py、api_automation.py（自动化的 HTTP 接口）、offsets.py
wxhook/automation/ 自动化引擎：store.py（设置 / 关键词 / 任务，logs/automation.db）、engine.py（事件线程 + 定时线程）、autoreply.py、ai.py、scheduler.py、notify.py、recent.py、audit.py、http.py
wxhook/static/     Swagger 静态资源（/docs 不依赖外网 CDN）
client/            桌面客户端（Electron + Vue 3 + Element Plus，TypeScript）：src/main（窗口、环境检测、两个进程的启动与复用）、src/preload、src/renderer（启动页 + 四个页面）、tests/（Vitest 单测 + 对着假网关的界面验收脚本）
research/          gateway.py + gateway.js（生产网关）、livetrace.js（调试探针）、uimap.js（界面发送链探针）、quotebuild.js（引用探针，带异常回溯）、dlreq.js / dltrace.js（图片下载探针）、sethooks.py、其它历史脚本
scripts/           ws_watch.py（实时打印 WS 推送）、send_check.py（发送并核对，含引用）、media_check.py（只构造不发送）、quote_build.py / quote_template.py（引用探针客户端）、demo_samples.py、deepview.py、
                   uimap_view.py、callwalk.py（调用图）、wxpe.py、sigport.py、thread_stacks.py、recover.ps1、click_real.ps1、list_windows.ps1
tests/             183 个测试通过（含 test_images.py、test_sendqueue.py 的持久化 / 子进程强杀恢复、test_hook_message.py 的会话与方向、test_transports.py 的真实发送函数、test_server_errors.py 的兜底 500、test_ai.py 的限流重试）
samples/           测试用的小文件（hello_wxhook.txt、wxhook_test.png、测试文件-wxhook.txt）；本机当前没有这个目录
logs/              gateway_events.jsonl（消息事件）、gateway_trace.jsonl、dbkeys*.json（**敏感**）、send_queue.db（发送队列镜像，同目录的 .lock 是进程独占锁）、automation.db（自动化设置：含 AI Key 和 Webhook 地址，**敏感**）、automation.jsonl（自动化动作记录）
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

## 八、桌面客户端与自动化（2026-12-05）

用户看过原型（`prototype/index.html`）后定方案：**Electron 壳 + Vue 3 + Element Plus**（Flutter 不能渲染 Vue 组件；Element UI 只支持 Vue 2，Vue 3 对应 Element Plus）。自动回复 / AI 回复 / 定时消息 / 掉线通知的**逻辑放在接口服务里**，客户端只做界面和进程管理；第一期**从项目目录启动**，不做安装包。

### 8.1 怎么跑
```powershell
cd client
corepack pnpm install      # 第一次。pnpm 不在 PATH 上，统一用 corepack pnpm；Electron 二进制由 scripts/install-electron.mjs 走镜像下载
corepack pnpm start        # 编译并启动
corepack pnpm dev          # 开发：改动即时生效
corepack pnpm test         # 客户端单元测试（Vitest）
corepack pnpm typecheck    # tsc + vue-tsc
corepack pnpm icons        # 改了图标图样（src/shared/robot-icon.mjs）后重新生成 build/ 下的位图
```
- 客户端启动流程：`python -m wxhook.envcheck --json` → 检测通过后**停在启动页，等用户点"立即开始"**（12-06 起，见 8.8；这一屏还可以"重新检测"）→ 启动 `python -m wxhook.server`（`WXHOOK_PORT` 跟随客户端端口，默认 8765）→ 启动 `research/gateway.py auto 0 --no-restart`。
  - 端口上已有**当前版本**的接口服务、或已有连接器在跑：直接复用。已有连接器时绝不再起一份（`procs.ts` 的 `startConnector` 每次都现查一遍进程，是硬保护）。
  - 端口上是**旧版本**的接口服务（`/openapi.json` 缺客户端要的接口，或没开放给界面来源的跨来源访问）：不进主界面，写明缺什么；用户确认后结束监听端口的进程（只认 `python.exe / pythonw.exe`，别的程序不碰），再启动新版本。
  - 没有可用密钥时连接器以退出码 3 结束（`--no-restart`），界面征得同意后才重启微信捕获。
  - 退出客户端只结束它自己启动的进程（`taskkill /F /T`，因为 venv 的 python.exe 是跳板）。
  - **关窗口不等于退出**（12-06 起，见 8.11）：点关闭只是收进托盘，程序继续在后台运行；从托盘右键菜单"退出"，确认后才真正退出。再启动一次客户端会把收在托盘里的窗口找回来。
- 联调用的环境变量：`WXHOOK_CLIENT_PORT`（换端口，界面跟着走）、`WXHOOK_CLIENT_NO_SPAWN=1`（只检测，不启动也不结束任何进程）、`WXHOOK_ROOT` / `WXHOOK_PYTHON`（指定项目目录或解释器）、`WXHOOK_CLIENT_DEVTOOLS=1`（开 DevTools）、`WXHOOK_CLIENT_USER_DATA=<目录>`（给验证实例一个独立的数据目录，单实例锁就不和用户正开着的实例冲突；**必须和 `WXHOOK_CLIENT_NO_SPAWN=1` 一起用**，见 8.9）、`WXHOOK_CLIENT_DEBUG_HOOKS=1`（把托盘菜单"退出"背后的动作和主窗口挂到主进程的 `globalThis.__wxhook` 上，配合 `--inspect=<端口>` 让验收脚本能调它们，见 8.11）、`WXHOOK_NATIVE_INPUT=1`（窗口场景用真实鼠标点两下，会短暂占用真实光标，见 8.12）。
- 窗口没有系统标题栏（Windows / Linux，见 8.9）：顶部 36px 是拖动区域，右上角是界面自己画的最小化 / 最大化 / 关闭。

### 8.2 自动化引擎要点（`wxhook/automation/`）
- 存储：`logs/automation.db`（SQLite，WAL）。默认全部关闭：自动回复关、AI 关、掉线通知关；`auto_download` 默认开。
- 自动回复判定顺序：方向必须是收到（`direction == "in"`）→ 总开关 → 回复范围（`in_scope`）→ 同会话 3 秒冷却 → 关键词（包含即命中，不区分大小写，多条命中取最早添加的）→ AI（带该会话最近 10 条、30 分钟内的消息作上下文；`MAX_TOKENS=500`、回复截到 2000 字；同一会话上一次回复还没生成完时，新消息不再触发 AI）。只处理 `text` / `quote` 两种消息。
- AI 接口限流（HTTP 429）自动重试（12-06 上线，见 8.7）：每 3 秒一次，一条消息从第一次请求起连同重试不超过 120 秒。等回复期间如果 AI 回复被关掉、回复范围变了或服务要停了，这条回复不再发出（流水账记 `skipped`）；发生过重试的回复在流水账里带 `retries` 次数。
- 定时任务：每联系人按 文本 → 图片 → 文件 入队，上一条有结果再发下一条；任一条失败则该联系人停止，余下标 `skipped`。到点时服务没开：24 小时内补发，超过标 `failed`。
- 掉线通知：每 5 秒看 `wxenv.main_pid()` 和 `logs/gateway_status.txt` 新增的 `detached` 行；首次只记初始状态，一次掉线只发一条，两条通知至少间隔 60 秒。Webhook 按前缀校验（企微 `qyapi.weixin.qq.com/cgi-bin/webhook/`、钉钉 `oapi.dingtalk.com/robot/send`），防两渠道填反。
- 引擎起不来（比如 `logs/` 不可写）：接口服务照常工作，自动化接口返回 503，`/api/status` 的 `automation` 为 false。
- 动作记录：`logs/automation.jsonl`（自动回复、任务开始结束、掉线通知），`GET /api/automation/log` 读末尾若干条。

### 8.3 验证记录（均为实际运行的结果）
| 项目 | 结果 |
|---|---|
| 服务端 pytest | 183 通过、2 跳过 |
| 客户端 Vitest | 47 通过（标准输出解析、启动状态机、展示规则、旧版服务判定、netstat 解析、关窗口 / 退出的去向与托盘菜单） |
| 对着假网关（`client/tests/mock_gateway.py`）的界面 DOM 断言 | 四个页面与弹窗 67 条全过（构建版与 `electron-vite dev` 各跑一遍）；"端口上是旧版服务"引导 9 条全过；启动流程与主界面骨架 23 条全过（12-06 加"立即开始"和自绘标题栏后重跑）；窗口按钮 18 条全过（位置、拖动区域、悬停样式、最小化 / 最大化 / 还原，状态向操作系统核对；**系统命中测试与真实鼠标端到端** 12-06 加入，见 8.12；点关闭收进托盘之后再退出）；弹窗与滚动条 36 条全过（12-06，见 8.10，改动前同一套断言只过 6 条）；程序图标与托盘 14 条全过（12-06，见 8.11）；图标文件缺失时关闭即退出 3 条全过 |
| 真实环境（客户端自己拉起两个进程） | 正常启动 15 条全过；"识别旧版服务 → 确认 → 替换" 17 条全过；修复 8.4 后收到的群消息显示为 群聊 + 群名 + 发言人。**这是 12-05 的结果**；12-06 加"立即开始"后 `accept_real.mjs` 已同步更新（改用 `enterWhenReady` 点按钮），但只做了语法检查，没有在真实环境重跑 |
| 退出客户端 | 它启动的网关、连接器全部结束，端口释放，无 electron 残留，微信不受影响 |
| `corepack pnpm start` / `electron-vite dev` | 两个脚本都实际启动过 |
| 定时消息真实发送（用户确认后，18:43） | 经界面新建任务（给文件传输助手发一条文本）→ 18:43:00 到点入队、队列条目 `sent`、18:43:02 任务完成（联系人数 1 / 成功 1 / 失败 0）→ 发送记录显示"发送成功"；动作记录 开始 / 发出 / 完成三条齐全。这条测试任务（id 1）留在 `logs/automation.db` 的记录里 |
| AI"测试连接"（12-06，修复 8.6 之后） | 用用户保存的真实配置（智谱 / GLM-4.7-Flash）：单独的网关进程上接口回 200（3.5 秒）；只检测模式的客户端连上去实际点按钮，界面显示"连接正常，模型回复：收到"。模型那边偶尔回 429（访问量过大），界面如实显示原因 |
| AI 限流重试（12-06，见 8.7） | 真实配置连调 10 轮：6 轮遇到 429（都是 0.2 秒返回），全部重试后成功，最长一轮 56.6 秒；单独的网关进程上接口 200；界面上点两轮，先显示等待提示、再显示"连接正常，模型回复：收到"（15.4 秒 / 44.2 秒），全程停在自动回复页 |

验收脚本的用法写在 `client/tests/accept_pages.mjs` 开头：用
`WXHOOK_CLIENT_PORT=8876 WXHOOK_CLIENT_NO_SPAWN=1 node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion . --remote-debugging-port=9333 --remote-allow-origins=*`
起客户端，再 `node tests/accept_pages.mjs [pages|outdated] [页面名…]`。断言全部是"从页面读到的事实"（DOM 文本、几何尺寸、行数），不依赖截图；故意触发的失败请求（404 / 400 / 502）登记后与实际收到的逐条比对。

**界面驱动的测试必须带上面两个 Chromium 启动参数**：客户端窗口被别的窗口完全挡住时，Chromium 把页面判成 `hidden`、暂停动画帧，Element Plus 弹窗的开合靠动画帧，会卡在关闭动画的中途（12-05 实测：`dialog-fade-leave-active` 不结束，点"取消"也关不掉，页面没有报错）。用户点得到按钮时窗口必然可见，所以日常使用不受影响；只是脚本驱动时窗口常被挡住。

**用户自己的客户端开着的时候怎么验证**（12-06 踩过）：验证实例要另起炉灶，否则两件事会出问题——① 撞上单实例锁，验证实例直接退出；② 重新构建 `out/` 会把用户那个实例还要加载的文件换掉（主界面和各页面是按文件名懒加载的），它点"立即开始"时就进不了主界面。做法（命令见 `client/tests/cdp.mjs` 开头）：构建到单独目录（`electron-vite build --outDir .verify-out`），用 `.verify-out/main/index.js` 启动并设 `WXHOOK_CLIENT_USER_DATA`。同一个仓库里同时有别的会话在工作时同理：各用各的假网关端口和调试端口（用 `WXHOOK_CLIENT_PORT` / `WXHOOK_DEBUG_PORT` 传），不要按端口去结束不是自己起的进程。

**还没做的验证（会发真实消息，用户选择暂不做）**：关键词触发自动回复（要另一个账号发消息进来）、掉线通知发到真实的群机器人。目前验证到"判定逻辑 + 假客户端发送"这一层。

### 8.4 修正：收到的消息会话取错字段（`client.py::parse_hook_message`）
- **现象**：消息面板里所有收到的消息"来源"都是同一个人（自己），群消息显示成单聊。
- **原因**：原代码对收到的消息取 `to`（`MessageInfo+0x38`）当会话。实测 107 条：`+0x18(from)` 才是发消息的一方——别人发来的消息 `from` = 会话（群 ID 或对方 wxid）、`to` = 自己；自己在手机上发出、同步到电脑的 8 条则 `from` = 自己、`to` = 对方。
- **影响**（修复前）：所有收到的消息 `username` = 自己、`is_group` 恒为 false → 白 / 黑名单匹配不上、AI 上下文把所有会话混在一起、`/api/image?to=` 传错会话、自己从手机发的关键词也会触发自动回复。
- **修法**：收到的消息按"不是自己的那一方"取会话（群 ID 优先）；`from` 或 `sender` 是自己的，`direction` 改记为 `out`。本机发出的消息仍取 wrapper 的 `talker`。
- 测试：`tests/test_hook_message.py` 7 条；真实环境复验通过。
- `gateway.js` 里 MessageInfo 的注释（"+0x18 发送人 +0x38 会话"）描述的是发送路径；同步路径的语义以 3.2 的补充说明为准。hook 代码本身没有动。

### 8.5 已知限制
- 最近消息只从接口服务启动后开始记，不补历史（读库有十几秒延迟且要全量解密）。
- 本机刚发出的图片在发送瞬间还没有服务器 ID，面板里先显示占位。
- AI 的 Key、Webhook 地址明文存 `logs/automation.db`；界面所在的来源（`app://wxhook`、`http://localhost:5173`）读得到完整 Key，其它来源只拿到打码后的值。
- 群聊里开"回复所有群聊"后 AI 会对每条消息回复；"@我才回复"的选项没做。
- 渲染层整体引入 Element Plus，首屏 JS 约 2.5 MB（本地加载，不影响使用）。
- 不在本期：安装包（NSIS 等安装器；便携目录 zip 已有，见 8.13）、自动更新、远程访问与鉴权。
- Windows 11 上新的托盘图标默认收在通知区域的溢出菜单里，要用户自己把它拖出来才能常驻。
- 首次收进托盘的系统通知（`tray.displayBalloon`）取决于 Windows 的通知设置，自动化里核对不了（只确认了事件 `balloon-show` 在本机会触发）。

### 8.6 修正：AI 请求把请求头和请求体传反（12-06，用户实测"测试连接"时发现）
- **现象**：网关、连接器都正常，点"测试连接"却报"连不上网关"。
- **根因**：`AIClient.reply` 调用发送函数时写成了 `self._post(url, headers, body, timeout)`，而 `post_json` 的参数顺序是 `(url, body, headers, timeout)`。请求体（里面有 `messages` 列表）被当成请求头，httpx 抛 `TypeError: Header value must be str or bytes, not list`。**所有 AI 请求**（测试连接和真正的 AI 自动回复）都受影响。
- **为什么显示成"连不上网关"**：接口没接住这个异常，框架回的是纯文本的 500，而且**不带跨来源响应头**，浏览器按跨来源失败处理，前端只能看到 `Failed to fetch`。
- **为什么测试没发现**：单测里的假发送函数是照着错误的调用顺序写的，真实的 `post_json` 从头到尾没被走到过。
- **修法**：
  - `ai.py`：按 `post_json` 的顺序传参；`http.py` 的 docstring 写明参数顺序。
  - `tests/fakes.py` 的 `captured` 改成和 `post_json` 同一个签名（请求体在前、请求头在后），相关断言的下标同步调整。
  - 新增 `tests/test_transports.py`：起一个本地 HTTP 服务当 AI 接口 / 群机器人，走**真实的**发送函数，核对实际收到的路径、请求头、请求体（三种 AI 格式、Webhook、从接口层打进去的整条链路，共 6 条）。
  - `server.py`：新增纯 ASGI 中间件 `_UnhandledErrors`，没被接住的异常回 JSON 的 500（`{"detail": "网关处理出错（TypeError）：…"}`），并把堆栈打到服务端的输出里。
  - **中间件的登记顺序不能反**：Starlette 里后登记的在最外层。必须先登记兜底、再登记跨来源中间件，兜底返回的响应才会经过跨来源中间件补上响应头（写反的版本被 `tests/test_server_errors.py` 当场抓住）。
  - 客户端 `api.ts`：`request()` 和 `errorMessage()` 用同一句"连不上网关"的文案；非 JSON 的错误响应把正文开头带出来。
- **教训**：注入的假函数只按签名写，等于把调用方的错误一起"实现"了一遍。凡是"调用方 + 可注入的传输函数"，至少要有一条用例走真实传输（打本机回环地址），核对线上实际收到的东西。

### 8.7 AI 接口限流（HTTP 429）自动重试（12-06，用户要求：间隔 3 秒、每条消息最长 120 秒）
- **策略**（`wxhook/automation/ai.py`，常量 `RETRY_STATUS / RETRY_INTERVAL / RETRY_BUDGET / RETRY_MIN_WINDOW`）：接口回 429 就等 3 秒再请求；从**第一次请求**算起，连同重试，一条消息最多 120 秒。正式的 AI 自动回复和"测试连接"走同一个 `AIClient.reply`，策略相同。其它错误（401、5xx、网络失败）不重试。
- **120 秒是怎么保证的**：每次请求的超时 = `min(单次上限 60 秒, 剩余时间)`，所以请求本身不会把总时间拖过预算；扣掉 3 秒等待后剩余不足 1 秒（`RETRY_MIN_WINDOW`）就不再重试——那种请求必然超时，只会让模型那边白算一遍。httpx 的超时是"多久收不到数据"而不是总时限，正常情况下一次请求的耗时约等于首字节时间，被这个上限约束住。
- **放弃时的提示**：`接口限流，已重试 N 次（共 X 秒）：接口限流（HTTP 429）：<接口给的原因>`；如果最后一次是请求超时，则是 `…已重试 N 次…：请求失败：ReadTimeout…`。
- **连带处理**（`autoreply.py`）：
  - 等回复可能长达一两分钟，这期间用户关掉 AI 回复 / 总开关、改了回复范围，或者服务要停了（`AutoReply.stop()` 置 `_stopping`）→ 回复**不再发出**，流水账记 `status=skipped`。发出前用 `_ai_allowed(chat)` 重新核对总开关、AI 开关和回复范围。
  - `AIClient(should_stop=…)`：等待重试的 3 秒里收到停止信号就立刻停手，不再发下一次请求（`Engine.ai_client(cfg, **options)` 把选项透传给 `AIClient`）。
  - 发生过重试的回复，流水账的 `queued` 条目带 `retries` 次数，用来解释"这条回复为什么慢"。
- **客户端**："测试连接"的请求超时从 65 秒放宽到 130 秒（`api.ts` 的 `testAi`）；等待期间显示"正在连接…接口限流时会每 3 秒自动重试，最长约 2 分钟"。
- **真实数据**（智谱 GLM-4.7-Flash，12-06 中午，`tests/temp_ai_probe.py` 探针，已删）：429 都在 0.2 秒返回；**单次成功请求经常要 30～55 秒**（模型负载高），偶尔 4～17 秒。连调 10 轮，6 轮遇到 429，重试 1～3 次后全部成功，最长一轮 56.6 秒。按这个延迟，如果一直限流，120 秒预算会在第 6～7 次请求前后用完。
- **测试**（共 14 条）：`test_ai.py` 8 条（重试成功、预算用尽、慢请求压缩剩余时间、剩余不足 1 秒不重试、其它错误不重试、重试后的网络错误带上下文、停止信号、测试连接同策略）；`test_autoreply.py` 4 条（流水账记重试次数、等待期间被关掉 / 范围变了 / 服务要停了都不发、预算用尽）；`test_api_automation.py` 1 条（接口层）；`test_transports.py` 1 条（本地 HTTP 服务先回真实的 429 再回 200）。时钟和等待都是注入的，测试不真等。
- **排查记录**：第一版界面验收里有一轮 140 秒没读到结果。事后能确认的：网关那边的请求已经完成（按代码逻辑不会超过 120 秒，但那一轮没有单独计时）、页面没有重载；推测那一轮的结尾是"限流 + 模型慢"叠加后的超时文案（脚本当时只认成功和 `HTTP 数字` 两种文案）。换成以"按钮停止转圈"为完成信号后复测通过。期间页面路由从自动回复回到了消息页一次，之后在监控路由的复测里没有复现（推测是验证用的窗口弹出时被点了导航），没有找到代码上的触发路径，留个记录。

### 8.8 启动页加"立即开始"、侧边栏顶部改成品牌标识（12-06，用户反馈）
- **启动流程**：环境检测通过后不再自动往下走，停在启动页显示"环境检测通过"卡片，等用户点**立即开始**（`data-testid="start-now"`）才启动连接器和网关、进入主界面；同一屏有"重新检测"，检测完仍然停在这里。没检测到微信 / 版本不符 / 检测出错这几种引导不受影响（它们本来就不往下走）。
  - 实现：`stores/startup.ts` 多一个阶段 `env-ok`；`check()` 通过后置为 `env-ok`（原来是直接 `startAll()`）。`StartupView.vue` 在 `env-ok` 显示 `.guide.ok.ready`。之后的流程（`startAll` → starting → ready / nokey…）没变。
- **侧边栏顶部**：原来是一个和"选中态导航项"同底色（`--primary-container`）、同形状的图标块，只是没有文字，看着像一个点不动的导航项。现在改成品牌标识：实心主色（`--primary`）小方块 + "wxhook" 名称 + 一条分隔线；从 `<nav>` 里移到外面的 `<aside class="rail">`（导航变成里面的 `<nav class="rail-nav">`），没有悬停 / 选中态，鼠标不是手型。
- **验收脚本同步**（`client/tests/`）：
  - `cdp.mjs` 新增 `enterWhenReady(page)`：等到出现"立即开始"就替用户点一下，再等到进入主界面或出现引导；新增 `screenshot(page, file, clip)`（给人看样式用，断言仍以 DOM 为准）。
  - `accept_nospawn.mjs`：启动页只在还没走完时检查——停在启动页（`phase=env-ok`、路由不在主界面）、五项都通过才出按钮、过 2 秒仍不自动往下走、"重新检测"后回到这一屏；新增品牌标识的断言（不在 `nav` 里、`cursor` 不是 `pointer`、带名称和分隔线、底色 `rgb(15, 118, 110)` 和选中项的浅色不同、导航里只有 4 个按钮）。连接器那条改成"显示和实际状态一致"（只检测模式下没有连接器时显示"未运行"也算对）。
  - `accept_pages.mjs`（含 `outdated`）、`accept_real.mjs`：开头改用 `enterWhenReady`。`accept_pages.mjs` 里任务日期不再写死，按当天算。
  - 结果：对着假网关，场景一 18/18、四个页面 67/67、旧版引导 9/9。`accept_real.mjs` 只做了语法检查，没有在真实环境重跑（会在真实微信上启动连接器，而用户的 AI 自动回复是开着的）。
- **顺手修掉的测试脚本问题**：假网关的定时任务相对"今天"生成，断言里写死日期的话隔天就失败。

### 8.9 自绘标题栏（12-06，用户要求：系统自带的控制条和界面不搭）
- **做法**：Windows / Linux 下 `BrowserWindow({ frame: false })`（`index.ts`）。`thickFrame` 默认保留，所以窗口仍有阴影和圆角、拖到屏幕边缘能分屏、边缘能拉伸、双击拖动区域能最大化——这些还由系统处理，界面只负责划出拖动区域。macOS 走 `titleBarStyle: 'hiddenInset'`，保留系统红绿灯，界面不画自己的按钮。
- **界面**：
  - 顶部 36px（`--titlebar-h`）是拖动区域（`-webkit-app-region: drag`）。主界面左边是品牌标识（改成横向的"标志 + wxhook"，占满这一条的高度），页面这一侧是一条空的 `.titleband`；启动页是贴在顶部的 `.startup > .titleband`。
  - 右上角是 `components/WindowControls.vue`：最小化 / 最大化（最大化后换成还原图标）/ 关闭，各 46×36，`position: fixed`、`z-index: 4000`（盖在弹窗遮罩之上）、`no-drag`。图标是照 Windows 11 样式自己画的细线 SVG。
  - `AppInfo.frameless` 告诉界面要不要画这些（`renderer/window.ts` 的 `customFrame`，在挂载之前由 `main.ts` 设好）。
- **主进程接口**（`ipc.ts`，预加载层是 `window.wxhook.window`）：`window:minimize`、`window:toggleMaximize`、`window:isMaximized`、`window:close`，以及最大化状态变化时推送 `window:maximized`（双击标题栏、Win + 方向键、拖到屏幕边缘也会变，界面据此换图标）。
  - 关闭按钮调的是 `win.close()`，和系统标题栏上的关闭是同一条路径：窗口关闭 → `window-all-closed` → `before-quit` 里结束自己启动的进程。这段逻辑没有改。
- **顺手改的**：客户端版本号改成读 `client/package.json`（`app.ts` 的 `appVersion()`）。直接用文件路径启动主脚本时 `app.getVersion()` 给的是 Electron 自己的版本（"关于"里显示成 45.6.1）。
- **验证**（`tests/accept_window.mjs`，13 条）：按钮位置（贴右上角、从左到右）、顶部和品牌标识是拖动区域、按钮不是；悬停样式；点最大化 → 系统报告已最大化、按钮变"还原"、再点还原到原大小；点最小化 → 系统报告已最小化 → 恢复后界面还在；点关闭 → 客户端退出。窗口的最小化 / 最大化状态是问操作系统得到的（`tests/winstate.ps1`，pwsh 7 执行；Electron 的调试协议没有查窗口状态的命令，那是 Chrome 才有的），不只看界面自己的说法。
  - 拖动窗口、双击最大化、贴边分屏需要真实的鼠标拖动，会抢用户正在用的鼠标，没有做自动化；依据是拖动区域是 Electron 的标准机制、`app-region: drag` 已在页面里核对到。
  - 没有在真实环境（会启动连接器）重跑关闭路径，原因同 8.8。
- **取舍**：最大化按钮上悬停不会再弹出 Windows 11 的分屏布局菜单（那是系统画按钮时才有的），贴边分屏和 `Win + 方向键`不受影响。
- **并行会话**：做的过程中另一个会话也在调这几个按钮的悬停样式（`app.css` 的 `.win-btn:hover`，改成了更明显的浅色底），并在 `accept_window.mjs` 里加了悬停断言；两边都在上面的 13 条里一起验过。

### 8.10 弹窗居中与内部滚动、全局滚动条（12-06，用户要求）
- **改动前的实际情况**（`tests/accept_dialogs.mjs` 跑改动前的构建，同一套断言只过 6/33）：Element Plus 的弹窗上边距固定 15vh（不居中），高度随内容一直长，超高了由弹窗外面整层遮罩滚动。在默认窗口（1280×800）下"新建定时消息"高 782px、顶部在 120px，底部到了 902px——**"创建任务"按钮在窗口外**；"选择联系人"底部 811px，也超了。滚动条是系统默认的，本机宽 15px。
- **弹窗**（`app.css` 末尾）：`.el-overlay-dialog` 改成 flex 居中（上下各留 24px）；`.el-dialog` 改成纵向 flex、`margin: 0`、`max-height: calc(100vh - 48px)`；标题和底部 `flex: none`，`.el-dialog__body { flex: 1 1 auto; min-height: 0; overflow: auto }`——内容超高时只在弹窗内部滚动。全局生效，不用逐个弹窗加属性。
  - 带列表的两个弹窗（选择联系人、发送记录）把内容区也做成纵向 flex：搜索框 / 分页不收缩，列表 `flex: 0 1 auto; min-height: 120px; max-height: 400px`——空间不够时列表先收缩、在自己内部滚动。
  - 确认框（ElMessageBox）本身已垂直居中，只加了高度上限和消息区滚动。
- **滚动条**（`app.css` 末尾）：`::-webkit-scrollbar` 占位 8px，滑块用 `border: 2px solid transparent; background-clip: padding-box` 做成 4px 的圆角细线，轨道透明，去掉箭头按钮。平时滑块透明，`*:hover::-webkit-scrollbar-thumb` 在指针位于可滚动元素上时显示（浅灰），滑块自己被悬停 / 拖动时更深。Element Plus 自带的 `el-scrollbar`（下拉面板、日期面板）同样处理。
- **踩到的坑**：只写 `*:hover::-webkit-scrollbar-thumb` **不生效**——Chromium 不会因为元素进入 / 离开 `:hover` 就重新计算它滚动条的样式（只有滚动条自己被鼠标碰到、或元素自身的样式变了才会）。表现是：鼠标从内容区移进来滑块不出现，直接放到滑块上才出现，移开也不消失；滚动一下也只是按旧样式重画。**解法**：声明一个不继承的自定义属性，并让 `:hover` 改它的值：
  ```css
  @property --wx-hovered { syntax: '<number>'; inherits: false; initial-value: 0; }
  :hover { --wx-hovered: 1; }
  ```
  这样处于悬停状态的元素（及其祖先链）自身有样式变化，滚动条跟着重算；不继承，所以不会连带子元素重算。
- **验收**（`tests/accept_dialogs.mjs`，36 条）：四个弹窗 + 一个嵌套的 + 确认框，在正常窗口和最小窗口（980×640，用 `tests/winstate.ps1 -Width -Height` 真改窗口大小）下各量一遍：垂直 / 水平居中（偏差 ≤ 2px）、整个弹窗在窗口内且外层遮罩不可滚动、超高时内容区滚动且标题和底部按钮位置不变（滚到底再量一次）、列表高度 ≤ 400px。滚动条：占位宽度 8px；用截图取滑块位置的像素，鼠标不在时和背景同色、移到表格上变成浅灰、再移开恢复。
  - 悬停用的是调试协议的合成鼠标事件（`moveMouse`），不动用户真实的鼠标。
  - 其余场景回归：23/23、67/67、9/9、13/13。

### 8.11 程序图标、关窗口收进托盘（12-06，用户要求：机器人简约风图标，替换 Electron 默认图标；关闭不退出、收进托盘，托盘右键可退出且要确认）
- **图标**：图样只有一个来源 `client/src/shared/robot-icon.mjs`（青绿渐变圆角方砖 + 白色机器人头：天线、两只眼睛、一张小嘴）。两种画法：`full` 带天线和嘴（48px 及以上），`compact` 只有头和眼睛、头放大（小尺寸下看得清）。
  - 位图：`corepack pnpm icons`（`scripts/make-icons.mjs`，用 Electron 的离屏窗口栅格化）输出到 `client/build/`——`icon.ico`（16 / 24 / 32 用简笔画法，48 / 64 / 128 / 256 用完整画法，每档直接放 PNG）、`icon.png`（512）、`tray-icon.png` 及 `@1.5x`～`@4x`。`corepack pnpm icons -- --preview <目录>` 另存放大 8 倍的预览图。**生成的文件要进仓库**（`.gitignore` 里放行了 `!client/build/`）。
  - 界面里的图标（`components/BrandMark.vue`：启动页 56px 完整画法，侧边栏 22px 简笔画法）是同一个函数现画的 SVG，位图文件缺了也照常显示。
  - 窗口图标 `BrowserWindow({ icon: build/icon.ico })`，Windows 按显示位置各取一档（用 `WM_GETICON` 取出来核对过：16px 和 32px 都是简笔画法，不是把大图硬缩小的）；`app.setAppUserModelId('com.wxhook.client')`，任务栏和系统通知靠它认程序。
- **托盘与关闭**（`index.ts`、`tray.ts`、纯逻辑 `lifecycle.ts`）：
  - 关窗口 ≠ 退出：点关闭（或 Alt+F4）时 `close` 事件被拦下、`win.hide()`，程序继续在后台运行。把窗口找回来的三条路：托盘左键单击、托盘右键"打开主界面"、**再启动一次客户端**（撞上单实例锁 → `second-instance`）。
  - 托盘右键"退出"：先把窗口显示出来，再请界面弹确认框（`app:request-quit`，和界面上其它确认框一个样式），确定后才 `app.quit()`（退出前照旧只结束自己启动的进程）。
  - 兜底：界面 3 秒内没应答（页面还没加载好、渲染进程卡死）就改用系统的确认框。请求带编号，界面应答时编号对不上（已经兜底过了）就不再弹——不然页面缓过来后会在系统确认框后面再补一个。
  - 退出流程开始后（`before-quit`）窗口的关闭一律放行，否则窗口关不掉、退出走不完；Windows 关机注销（窗口的 `session-end`）同理。
  - 托盘创建失败（图标文件读不到）：`AppInfo.tray = false`，关闭就是退出，日志写明原因。
- **踩到的坑**：
  - Electron 离屏窗口有最小尺寸，`setContentSize(16, 16)` 不生效，小图被画在大画布的左上角。做法：画布固定 512，`capturePage({ x: 0, y: 0, width: size, height: size })` 只截目标区域。
  - **svg 是行内元素，会跟着文字基线摆放**：直接放进 `<body>` 时 16px 的图整体下移 3px（顶部空 3 行、底部被截掉），32px 下移 1px，大尺寸看不出来。看放大预览时把顶部那几行透明当成了留白，没发现；直到用 `WM_GETICON` 把窗口实际持有的小图标取出来逐像素看才抓到。修法：栅格化时给 svg 加 `display: block`；生成器加了断言——四边透明留白上下、左右必须一致（差超过 1 行直接报错）。把 `display: block` 去掉做过变异验证：16px 那档报"图形没有摆正（上 3 / 下 0）"，不写任何文件。
  - `nativeImage.createFromPath('tray-icon.png')` 会自动带上同目录的 `@1.5x / @2x / @3x / @4x`（实测 `getScaleFactors()` 是 `[1, 2, 3, 4, 1.5]`），不用自己 `addRepresentation`。
  - Electron 45 的类型里 `app` 没有 `session-end`，要用窗口的 `win.on('session-end')`。
  - Win11 上新的托盘图标默认收在溢出菜单里，自动化里读不到；改用两条旁证——主进程报告 `tray=true`，进程里有托盘图标的宿主窗口 `Electron_NotifyIconHostWindow`。
  - 模拟"界面卡住"不能用调试器的 `Debugger.pause`：实测暂停后页面不再跑定时器和微任务，但主进程发来的 IPC 照样被处理、照样应答。用一段 8 秒的死循环占住主线程才是真的卡住。
- **验收**：
  - `tests/lifecycle.test.ts` 6 条：有托盘时关闭是收起、没有托盘时是退出、退出流程开始后放行、第一次收起才提示、托盘菜单两项各连到对应动作。
  - `tests/accept_tray.mjs` 14 条：启动页 / 侧边栏的图标（尺寸、完整或简笔画法、渐变填充、外层没有色块）；窗口实际持有的图标（`tests/winicon.ps1` 用 `WM_GETICON` 取，核对尺寸和取样点颜色）；点关闭 → 操作系统报告窗口不可见、页面还连得上、停在原来那一页；再启动一个实例 → 它立刻退出、原窗口回到屏幕上；托盘"退出" → 界面里的确认框（居中、文案、按钮），取消不退出；窗口收在托盘里时选"退出" → 窗口先回来再弹框；页面卡住 → 系统的确认框（标题一致），点取消后页面缓过来不再补弹；最后确定退出。
    - 托盘菜单是系统的菜单，自动化里点不到：客户端带 `WXHOOK_CLIENT_DEBUG_HOOKS=1` 和 `--inspect=9229` 启动，脚本经主进程的调试端口调用菜单背后的同一个动作（`requestQuit`）。菜单本身的点击要手测。
  - `tests/accept_tray_missing.mjs` 3 条：把 `build/` 临时改名后启动——界面里的图标照常显示，`tray=false`，关闭按钮的提示不再提托盘，点关闭直接退出。
  - 其余场景回归：23/23、67/67、9/9、14/14、36/36（弹窗场景连跑三遍）。
  - 顺手修掉的两处验收脚本问题：`accept_dialogs.mjs` 写死了点 1 号任务的"取消"，而 `accept_pages.mjs` 跑过之后它已经是"已取消"（改成挑任意一个还能取消的任务）；滚动条悬停检查盯着固定的一点取像素，假网关每 5 秒推一条消息、表格一重排滑块就挪开（改成沿滚动条中线取一串点的最小值）。
  - 没有在真实环境（会启动连接器）重跑，原因同 8.8。

### 8.12 窗口按钮点不动：整个顶栏被系统当成标题栏拖动区（12-06，用户报告"最小化、关闭点击无效，三个按钮都没有悬停"）
- **现象**：真实鼠标点最小化 / 最大化 / 关闭都没有任何效果，三个按钮也没有悬停样式。自绘标题栏（8.9）上线后一直如此。
- **根因**：Chromium 收集 `-webkit-app-region` 可拖动区域时，**漏掉了 `position: fixed` 这类合成层里元素的 `no-drag`**。右上角的 `.win-controls` 是 `position: fixed`，它的 `no-drag` 没进区域映射 → 系统命中测试（`WM_NCHITTEST`）把整条顶栏（含三个按钮的位置）都判成 `HTCAPTION`：真实点击被当成"开始拖动窗口"，根本不进页面——没有悬停、没有点击。
- **为什么验收一直是绿的**：调试协议（CDP）的合成输入（`Input.dispatchMouseEvent`、DOM `.click()`）都**绕过系统命中测试**，直插渲染层。当时 8.9 的"点最大化 → 系统报告已最大化"用的全是合成点击，所以 13 条全过。教训：凡是 `app-region` / 系统命中测试相关的东西，DOM 断言和合成点击都可能测不到，必须直接问操作系统。
- **修法**：在顶栏（`.titleband`）里加一块普通文档流的 `<span class="win-controls-zone">`（`position: absolute; right: 0`，宽 = 三个按钮，高 = 100%，`no-drag`）——同一个映射里就有了按钮区域的"洞"，系统命中测试把按钮区域还给页面；按钮本身仍是 fixed + z-index 4000，页面点击还是落在按钮上。两条视图（主界面 / 启动页）都加了。验证：`WM_NCHITTEST` 探针显示三个按钮位置 HTCAPTION → HTCLIENT，顶栏其余部分仍是 HTCAPTION（拖动不受影响）。
- **排查记录**（过程中的弯路，留档）：
  - 一度怀疑"最大化之后输入映射错位"：在最大化状态下用 CDP 输入点到最小化按钮，悬停链解析到了窗口底部的状态栏（Y 坐标像是被翻转到 1032−18）。这条路无法稳定复现（多路径多轮只出现过一次），与上面的确定性根因是两回事；修复后各种顺序的真实点击（普通、最大化、最小化恢复循环）都稳定通过，先按"偶发的上游输入映射竞态"记录，不再追。模拟"页面卡住"时也确认过：`Debugger.pause` 暂停页面后主进程发来的 IPC 照样被处理，不能用来模拟界面不应答（8.11 用的死循环才是）。
  - 修复手段试过 `webContents.invalidate`、`focus`、hide+show、边界 1px 抖动、渲染层闪改 `app-region`、重排——对 HTCAPTION 全部无效（区域映射的内容没错，错在收集时就没算上 fixed 层），只有"在普通文档流里补 no-drag"有效。
  - 假网关在 Windows 上重复绑定同一端口（Python 的 `SO_REUSEADDR`）会让两个网关同时 LISTEN，杀进程要按端口把 PID 收集干净，不然客户端连到旧网关、种子数据早被实时推送挤光。
- **验收补强**（`client/tests/`）：
  - 新增 `httest.ps1` + `cdp.mjs` 的 `hitTests(page, points)`：直接问操作系统一批点的命中分类。`accept_window.mjs` 新增断言：三个按钮的位置是 HTCLIENT、顶栏其余部分是 HTCAPTION。
  - 新增 `native_click.ps1`（真实鼠标点击，会短暂占用真实光标，保存并恢复光标位置）：`accept_window.mjs` 在 `WXHOOK_NATIVE_INPUT=1` 时用真实鼠标走一遍 最小化 → 双击顶栏最大化 → 点"还原"。从后台脚本发起点击要先敲一下 ALT 再 `SetForegroundWindow`，否则第一次点击只用于激活窗口（被吞），表现为偶发失效。
  - 该场景现有 18 条：位置 / 拖动区域 / 悬停样式 / 最大化还原 / 最小化恢复 / 系统命中测试 /（可选）真实鼠标端到端 / 关闭收进托盘后退出。
- **结果**：`WXHOOK_NATIVE_INPUT=1` 下窗口场景 18/18；其余场景回归 23/23、67/67、36/36、14/14、3/3；typecheck、Vitest 47 条全过。

### 8.13 发布打包：客户端 + 网关 + 连接器全部打成 exe（12-06，用户要发 releases）
- **产物**（`client/dist/`）：`wxhook-v<版本>-win64.zip`（0.1.0 为 285MB），解压即用的便携目录：`wxhook.exe`（客户端）+ `resources/bin/` 三个命令行 exe（`wxhook-server.exe` 网关、`wxhook-gateway.exe` 连接器、`wxhook-envcheck.exe` 环境检测，共享一份 PyInstaller `_internal`）+ `使用说明.txt`。没有安装包：数据（`logs/`）写在解压目录，别放进 Program Files。
- **一条命令**：`.venv\Scripts\python.exe scripts\build_release.py`（`--skip-tool` / `--skip-client` / `--skip-zip` 分步跳过）。步骤：PyInstaller（spec：`packaging/wxhook-tool.spec`，MERGE 把三个入口的公共依赖去重成一份 `_internal`）→ electron-builder（`client/electron-builder.yml`，目录版 `--dir`，PyInstaller 产物经 extraResources 进 `resources/bin/`）→ 组装 zip（版本号取自 `client/package.json`）。
- **打包模式的客户端**（`client/src/main/`）：`app.ts` 的 `findToolDir()` 在 `resources/bin` 里找到三个 exe（环境变量 `WXHOOK_TOOL_DIR` 可覆盖，开发机可用 PyInstaller 产物目录直接测打包模式）就进入打包模式——`procs.ts` 拉起 `wxhook-server.exe` / `wxhook-gateway.exe`（参数与源码模式一致，去掉脚本路径前缀）、`envcheck.ts` 跑 `wxhook-envcheck.exe`；子进程以 `WXHOOK_APP_DIR=<客户端 exe 所在目录>` 收到数据目录，`logs/`（automation.db、send_queue.db、gateway_status.txt）全部落在便携目录。开发模式（venv 的 python）路径不变。进程识别同步扩展：连接器除了 `research/gateway.py` 命令行特征也认 `wxhook-gateway.exe` 镜像名；`replaceServer` 可安全结束的监听进程也认 `wxhook-server.exe`。
- **Python 侧的最小改动**（两处，均向后兼容）：`wxhook/server.py` 与 `research/gateway.py` 的 `ROOT` 支持 `WXHOOK_APP_DIR` 环境变量（数据目录）；gateway.js 路径在冻结态取 `sys._MEIPASS` 下的 `research/gateway.js`（`WXHOOK_JS` 始终可覆盖）。
- **依赖分布**（spec 里的 excludes 依据）：`frida` 只有连接器用；`av`（图片转码）只有网关链路用；`uiautomation` 是 `wxenv` 顶层导入所以三处都有（它自己对 `wmi` 是延迟导入，缺失可接受）。三 exe 共享后 `_internal` 332MB（frida + ffmpeg + Electron 无关），zip 285MB。
- **踩到的坑**（都在 `scripts/build_release.py` 里修掉了）：
  - **electron-builder 会把上一次的旧 `out/` 原样打进包**——它不构建，只收集。第一版脚本漏了 `pnpm run build`，打出来的客户端还是旧代码（打包模式没生效，E2E 里客户端退回用 venv python 起服务，任务列表里根本没有 wxhook-server.exe，靠这个现象抓出来的）。脚本已改成先 `pnpm run build` 再 electron-builder。
  - `corepack` / `pnpm` 在 Windows 是 `.cmd` 垫片，Python 的 `subprocess` 按名字找不到（只补 `.exe`）：解析 `shutil.which()` 全路径并经 `cmd /c` 调用。
  - `.venv` 是 uv 建的、没有 pip 模块：装 PyInstaller 走 `uv pip install --python .venv\Scripts\python.exe`。
  - pnpm 11 的构建脚本许可在 `client/pnpm-workspace.yaml` 的 `allowBuilds`（package.json 的 `pnpm` 字段不再读取）；electron-builder 的传递依赖 `electron-winstaller` 用不到，显式 `false`，否则 `pnpm install` 以非零退出。
  - `Path.with_suffix('.zip')` 会把 `wxhook-v0.1.0-win64` 里的 `.0-win64` 当后缀替换掉（产物名变成 wxhook-v0.1.zip）：zip 名用字符串拼接。
  - electron-builder 默认把生产依赖拷进 `resources/app/node_modules`（78MB，运行时用不到——依赖都已被 vite 打进 out/）：`files` 里 `!node_modules/**`。`asar` 必须关：应用用自定义协议从磁盘读 `out/renderer`。Electron 二进制复用本地已装的（`electronDist: node_modules/electron/dist`），rcedit 等辅助二进制走 npmmirror（环境变量在脚本里设）。
  - 客户端 exe 图标：electron-builder 用 `build/icon.ico` 写进 exe（`ExtractAssociatedIcon` 核对过是机器人）；窗口/托盘图标本来就是自己的。
- **验证记录**：envcheck exe 真机跑通（JSON 与 venv 版一致）；server exe 冒烟（24 个接口、`/docs` 200、`logs/` 落在 `WXHOOK_APP_DIR`）；gateway exe **没有运行过**（会注入微信；只核对了构建警告里没有 frida 缺失）；打包 exe 上 accept_nospawn 23/23（app:// 协议、图标、托盘、命中测试）；拉起链路 E2E（连接器用 wxhook-envcheck.exe 冒充，避免双 hook）：打包版环境检测 ✓ → 网关 exe 由客户端拉起并在 8765 服务 ✓ → 替身按预期退出 ✓ → 退出客户端后端口释放、无进程残留 ✓、`logs/` 在便携目录 ✓；dev 模式回归 23/23、18/18（含真实鼠标）。
- **发布前建议**：第一次真实使用（连接器 exe 附加微信）留给发布者在实机点一遍"立即开始"确认；exe 无签名，Windows SmartScreen 会拦一次（"仍要运行"），杀软可能误报——README 注意事项里已有提示。
