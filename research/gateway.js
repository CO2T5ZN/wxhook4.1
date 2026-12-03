// gateway.js — 常驻网关代理（由 gateway.py 以 attach 模式注入到已登录的微信 4.1.12.55）。
// 只挂 3 类 hook，回调里只按固定偏移读字段（不做调用栈回溯、不做试探性解引用）：
//   · 数据库密钥：aesni_set_encrypt_key / aesni_set_decrypt_key
//   · 发送捕获：ProcessOne（0x1787280，本机发出的所有类型消息都会经过）
//   · 接收捕获：AddMessageListToDBForSync（0x37C7860，同步到的所有类型消息都会经过）
// 实测教训：hook 多、回调重（回溯 + 探测式读内存）时微信会在流水线里崩溃，所以这里刻意保持极简。
// 调试用的重型探针在 research/livetrace.js，只在有人盯着时用。
'use strict';
const mod = Process.getModuleByName('Weixin.dll');
let base = mod.base;
const LO = base, HI = base.add(mod.size);
const RVA = {
  aesni_set_encrypt_key: 0x570FA20,
  aesni_set_decrypt_key: 0x570F9B0,
  // 消息对象工厂（rcx=出参 shared_ptr{obj,ctrl}）：文本 0x798 字节 / 基类(文件) 0x758 / 图片 0x7E8
  factory_text: 0x6CE900,
  factory_base: 0x2C273E0,
  factory_image: 0x1CB1370,
  // 引用回复：N = 消息对象 +0x1F0（optional A 在 N+0x00，标志 N+0x50；optional B 在 N+0x58，标志 N+0x498）
  quote_getB: 0x25B2F70,      // (N) → B*（未启用时返回静态默认 B）
  quote_ensureB: 0x25B2F30,   // (N, 默认B) → 把默认 B 拷入 N、启用 B、重建 A
  info_ctrl_vtable: 0x88F5E88, // make_shared<MessageInfo> 的控制块虚表
  info_ctor: 0xA46950,          // MessageInfo 构造（this，无其它参数）
  send_message: 0x197CD40,
  list_vtable: 0x8C64BB8,
  op_new: 0x6F54F1C,
  create_param2: 0xE960,
  list_factory: 0x1950F50,
  cb_a_vtable: 0x942BD48,
  cb_b_vtable: 0x942BC88,
  process_one: 0x1787280,
  recv_for_sync: 0x37C7860,
  // MessageManager::创建图片/文件下载任务 0x1790D00(this, &out_task, &sp<MessageInfo>, level, scene, &opts)
  img_task: 0x1790D00,
};
// 已核对的对象布局（见 STATUS.md）：
//   wrapper(vt 0x905B2E8): +0x08 {消息对象*,ctrl}  +0x18 {MessageInfo*,ctrl}  +0x38 std::string 会话id
//   TextMessage(vt 0x89A6E38): +0x118 u32 类型 +0x11C u32 子类型 +0x6F8 客户端消息GUID +0x758 正文 +0x778 @列表
//       引用: +0x300 被引用svrid +0x258 被引用发言人 +0x278 被引用会话 +0x328 被引用正文 +0x348 被引用source +0x518 显示名
//   MediaMessage(vt 0x8C65288): +0x1F8 appmsg XML(文件) +0x218 msgsource +0x2C0 文件名 +0x300 md5
//   基类 Message(vt 0x89A6FC8, 0x758)：界面发"文件"用的就是基类实例。+0xB0 会话 +0xD0 媒体标志(界面置1) +0x118/+0x11C 类型/子类型(文件 49/6)
//       +0x120 std::wstring 本地完整路径 +0x1A8 std::string 文件名 +0x1C8 u64 文件大小 +0x6F8 客户端消息GUID(构造时生成)
//   TextMessage(基类+0x40): +0x758 正文 +0x778 @列表
//   ImageMessage(vt 0x8C2BD28, 基类+0x90): 类型 +0x118=3，其余同基类；尾部 +0x758.. 由图片类构造函数置默认值（与界面对象一致，不要改）
//   界面对图片/文件只填 会话/类型/路径/文件名/大小，上传 CDN、生成 XML 都由之后的流水线完成；入口与文本相同(send_message)。
//   MessageInfo(vt 0x88F5F18, 0x2E0 字节): +0x0C u32 类型 +0x10 u32 子类型 +0x18 发送人 +0x38 会话 +0x58 实际发言人
//       +0x148 svrid +0x150 创建时间ms +0x160/+0x164 创建时间s(接收在前者、发送在后者) +0x168 status +0x180 正文 +0x1C0 msgsource
const VT = { wrapper: 0x905B2E8, text: 0x89A6E38, media: 0x8C65288, image: 0x8C2BD28, base: 0x89A6FC8, info: 0x88F5F18 };
const MAX_STR = 65536;
let installed = false;
const seenKeys = new Set();

function hex(p, n) { return Array.from(new Uint8Array(ptr(p).readByteArray(n))).map(b => b.toString(16).padStart(2, '0')).join(''); }

// MSVC std::string：{16 字节 union|ptr, len, cap}，cap==0xF 为内联，堆串 cap 恒为 15 mod 16
function readStr(p) {
  try {
    const len = p.add(16).readU64().toNumber();
    const cap = p.add(24).readU64().toNumber();
    if (len > MAX_STR || cap < len || (cap !== 0xF && (cap & 0xF) !== 0xF)) return '';
    const data = cap === 0xF ? p : p.readPointer();
    if (cap !== 0xF && data.isNull()) return '';
    return data.readUtf8String(len);
  } catch (e) { return ''; }
}
function u32(p) { try { return p.readU32(); } catch (e) { return 0; } }
function u64(p) { try { return p.readU64().toString(); } catch (e) { return '0'; } }
// MSVC std::wstring：{16 字节 union|ptr(8 个 wchar), len(字符数), cap(字符数)}，内联 cap==7；堆串按 8 个 wchar 对齐，cap ≡ 7 mod 8
function readWStr(p) {
  try {
    const len = p.add(16).readU64().toNumber();
    const cap = p.add(24).readU64().toNumber();
    if (len > MAX_STR || cap < len || (cap !== 7 && (cap & 7) !== 7)) return '';
    const data = cap === 7 ? p : p.readPointer();
    if (cap !== 7 && data.isNull()) return '';
    return data.readUtf16String(len);
  } catch (e) { return ''; }
}
function vtRva(p) {
  try { const vt = p.readPointer(); return (vt.compare(LO) >= 0 && vt.compare(HI) < 0) ? vt.sub(LO).toUInt32() : 0; } catch (e) { return 0; }
}

function readMsgInfo(p, o) {
  o.type = u32(p.add(0x0C));
  o.subtype = u32(p.add(0x10));
  o.from = readStr(p.add(0x18));
  o.to = readStr(p.add(0x38));
  o.sender = readStr(p.add(0x58));
  o.svrid = u64(p.add(0x148));
  o.create_ms = u64(p.add(0x150));
  // 创建时间(秒)：接收路径在 +0x160，发送路径在 +0x164（实测两种消息各占一个，另一个为 0）
  o.create = u32(p.add(0x160)) || u32(p.add(0x164));
  o.status = u32(p.add(0x168));
}

// 本机发出的消息：r8 是栈上的 {wrapper*, ctrl}
function readOutgoing(ctx) {
  const w = ctx.r8.readPointer();
  if (w.isNull() || vtRva(w) !== VT.wrapper) return null;
  const o = { dir: 'out' };
  o.talker = readStr(w.add(0x38));
  const info = w.add(0x18).readPointer();
  if (vtRva(info) === VT.info) readMsgInfo(info, o);
  const m = w.add(0x08).readPointer();
  const vt = vtRva(m);
  o.cls = vt.toString(16);
  if (vt === VT.text) {
    o.content = readStr(m.add(0x758));
    o.atlist = readStr(m.add(0x778));
    o.guid = readStr(m.add(0x6F8));
    if (o.type === 0) o.type = u32(m.add(0x118));
    if (o.subtype === 0) o.subtype = u32(m.add(0x11C));
    if (o.subtype === 57) {
      o.refer = { svrid: u64(m.add(0x300)), from: readStr(m.add(0x258)), chat: readStr(m.add(0x278)), content: readStr(m.add(0x328)),
                  source: readStr(m.add(0x348)), name: readStr(m.add(0x518)), type: u32(m.add(0x240)), create: u32(m.add(0x210)) };
    }
  } else if (vt === VT.media) {
    o.content = readStr(m.add(0x1F8));
    o.source = readStr(m.add(0x218));
    o.title = readStr(m.add(0x2C0));
    o.md5 = readStr(m.add(0x300));
  } else if (vt === VT.image || vt === VT.base) {
    // 界面/本 hook 发出的图片、文件对象：本地路径 + 文件名 + 大小
    o.path = readWStr(m.add(0x120));
    o.title = readStr(m.add(0x1A8));
    o.size = u64(m.add(0x1C8));
    o.guid = readStr(m.add(0x6F8));
    if (o.type === 0) o.type = u32(m.add(0x118));
    if (o.subtype === 0) o.subtype = u32(m.add(0x11C));
  } else {
    // 其它消息类：readStr 会校验 std::string 头，按两个已知正文位置各试一次
    o.content = readStr(m.add(0x758)) || readStr(m.add(0x1F8));
    o.guid = readStr(m.add(0x6F8));
  }
  return o;
}

// 同步到的消息：r8 → vector<MessageInfo{0x2E0}>（按值存放）
function readIncoming(ctx) {
  const out = [];
  const v = ctx.r8;
  const b = v.readPointer(), e = v.add(8).readPointer();
  if (b.isNull() || e.compare(b) <= 0) return out;
  const n = Math.min(e.sub(b).toInt32() / 0x2E0, 64);
  for (let i = 0; i < n; i++) {
    const p = b.add(i * 0x2E0);
    if (vtRva(p) !== VT.info) break;
    const o = { dir: 'in' };
    readMsgInfo(p, o);
    o.content = readStr(p.add(0x180));
    o.source = readStr(p.add(0x1C0));
    out.push(o);
  }
  return out;
}

// ---- 图片下载（中图 / 高清）----
// 微信收到图片只自动下载缩略图。所有下载任务都由
//   MessageManager::0x1790D00(this, &out_task, &sp<MessageInfo>, level, scene, &opts)
// 创建（界面点开图片：ImageMessageLoadImageStrategy 0x3A20C40 → 0x1790C10 → 0x1790D00；
// level 1 = 中图，2 = 高清，scene 0xC8，opts = {int 1, "", "", 0}）。
// 管理器对象与线程上下文绑定：取法 0x6CEA20(0x339480(0x42010())) 内部 0x44DDB0 读线程局部存储，
// 在非微信线程上取会空指针访问违例。所以不自己取管理器，而是在微信为缩略图调用 0x1790D00 的 onLeave 里
// （同一条线程，rcx = 管理器、r8 = &sp 现成）给同一条消息再补发一次。回调里只读类型 / 发送标志两个字段。
// IMG.auto：0 不补发，1 补发中图（imgcfg 可在线改）；IMG.chats 非空时只对这些会话补发（调试用）。
// level 语义（2026-12-03 实测定）：level 1 = 缩略图级别（收图时微信已自己下过，再请求是空跑），**level 2 = 中图**。
// **必须用"完整 MessageInfo"发请求**（15:09 探针验证成功）：收图路径的对象缺 +0x280 图片子对象，
// 直接拿去发 level 2 任务"中图能落地但异步后处理必崩"（14:31 三轮崩溃，崩点 0x503BBF0 虚比较器，vtable 垃圾值）。
// 完整版构建：0x17BAD10(out vector<wrapper>, &talker, &vector<MessageInfo>) 内部造好完整 MessageInfo 放 wrapper+0x2C0，
// 0xA66580(&out_sp, wrapper) 只是拷那个 shared_ptr。全程在微信线程（本 hook 的 onLeave）里做。
// 返回的任务句柄不释放（释放需要原子指令 shellcode，Memory.protect 生成的页不可执行；泄漏一个任务对象无害）。
// 任务句柄不能马上释放：微信自己的调用方会 co_await 这个任务、等它跑完才析构；刚创建就放手引用计数归零，
// 会把还在跑的任务析构掉（访问违例，约 11 秒后进程退出）。所以先攒着 IMG.keepMs 毫秒，之后在下一次回调
// （仍是微信线程）里释放；IMG.release=false 时只攒不放（调试用）。
const IMG = { auto: 1, scene: 0xC8, opt: 1, chats: [], verbose: false, nested: false, count: 0, done: {} };
let decRef = null;
function makeDecRef() {
  // lock dec dword [rcx]; movsxd rax, eax; ret —— 微信控制块引用计数在 +8，没有现成的原子操作接口
  const p = Memory.alloc(Process.pageSize);
  Memory.patchCode(p, 8, code => { code.writeByteArray([0xF0, 0xFF, 0x09, 0x48, 0x63, 0xC0, 0xC3]); });
  return new NativeFunction(p, 'int', ['pointer']);
}
// 释放一个 shared_ptr 的引用（与原生代码的序列一致：引用归零销毁对象，弱引用归零释放控制块）
function releaseCtrl(c) {
  if (c.isNull()) return;
  if (decRef(c.add(8)) === 0) {
    new NativeFunction(c.readPointer().readPointer(), 'void', ['pointer'])(c);
    if (decRef(c.add(0xC)) === 0) new NativeFunction(c.readPointer().add(8).readPointer(), 'void', ['pointer'])(c);
  }
}
// opts = {int 1, std::wstring "", std::wstring ""}（0x48 字节）。注意是宽字符串：内联 cap 为 7（构造函数 0x97E20），
// 按窄字符串的 cap=0xF 填会被当成堆指针拷贝 → 访问违例
// 缓冲区一律用微信自己的堆（operator new）分配且永不释放（每张图 96 字节）：任务会按指针引用 opts，
// 微信自己的调用方把它放在协程帧上、等任务结束才销毁；用 Frida 的 Memory.alloc 会在 JS 失去引用后被回收，
// 任务再用就是堆损坏（0xC0000374，2026-12-03 01:21 / 02:03 两次崩溃的转储都是这个签名）
function makeImgOpts(opt) {
  const o = allocWx(0x50); o.writeU32(opt);
  o.add(8).writeU64(0); o.add(0x10).writeU64(0); o.add(0x18).writeU64(7);
  o.add(0x28).writeU64(0); o.add(0x30).writeU64(0); o.add(0x38).writeU64(7);
  return o;
}
// 返回 {task, ctrl}：调用方负责在任务跑完后 releaseCtrl(ctrl)
function imgRequest(mgr, sp, level) {
  const out = allocWx(16), opts = makeImgOpts(IMG.opt);
  const f = new NativeFunction(base.add(RVA.img_task), 'pointer', ['pointer', 'pointer', 'pointer', 'int', 'int', 'pointer']);
  f(mgr, out, sp, level, IMG.scene, opts);
  return { task: out.readPointer(), ctrl: out.add(8).readPointer() };
}
// ---- 完整 wrapper 路线：从收图路径的（不完整）MessageInfo 构建完整版；微信堆分配、不释放 ----
function allocKeep(n) { const p = opNew(n); keep.push(p); return p; }
function writeWxString(p, str) {
  const bytes = utf8Bytes(str); const len = bytes.length;
  if (len < 16) {
    p.writeByteArray(new Uint8Array(16)); for (let i = 0; i < len; i++) p.add(i).writeU8(bytes[i]);
    p.add(16).writeU64(len); p.add(24).writeU64(0xF);
  } else {
    const cap = ((len + 1 + 15) & ~15) - 1;
    const buf = allocKeep(cap + 1);
    for (let i = 0; i < len; i++) buf.add(i).writeU8(bytes[i]); buf.add(len).writeU8(0);
    p.writePointer(buf); p.add(16).writeU64(len); p.add(24).writeU64(cap);
  }
}
const F = {};
function buildFullSp(obj) {
  if (!F.build) {
    F.build = {
      bad10: new NativeFunction(base.add(0x17BAD10), 'pointer', ['pointer', 'pointer', 'pointer']),
      a66580: new NativeFunction(base.add(0xA66580), 'pointer', ['pointer', 'pointer']),
      micopy: new NativeFunction(base.add(0x153DCB0), 'pointer', ['pointer', 'pointer']),
    };
  }
  const talker = readStr(obj.add(0x38));
  const st = allocKeep(0x40); writeWxString(st, talker);
  const elem = allocKeep(0x2E0); F.build.micopy(elem, obj);
  const vec = allocKeep(0x18);
  vec.writePointer(elem); vec.add(8).writePointer(elem.add(0x2E0)); vec.add(0x10).writePointer(elem.add(0x2E0));
  const out = allocKeep(0x18); out.writeByteArray(new Uint8Array(0x18));
  F.build.bad10(out, st, vec);
  const w = out.readPointer();
  if (w.isNull() || out.add(8).readPointer().sub(w).toInt32() < 0x440) throw new Error('wrapper vector empty');
  const sp = allocKeep(16); sp.writeByteArray(new Uint8Array(16));
  F.build.a66580(sp, w);
  return { sp: sp, obj: sp.readPointer(), ctrl: sp.add(8).readPointer() };
}
function flushHeld(now) {
  if (!IMG.release || !IMG.held.length) return;
  const keep = [];
  for (const h of IMG.held) {
    // 任务对象 +0xC4 是状态（0x36A0B0 就是读它）：0 = 还在跑，非 0 = 已结束。没结束的一律不释放
    if (now - h.ts < IMG.keepMs || u32(h.task.add(0xC4)) === 0) { keep.push(h); continue; }
    if (IMG.verbose) send({ t: 'log', msg: 'imgtask release level=' + h.level + ' status=' + u32(h.task.add(0xC4)) + ' refs=' + u32(h.ctrl.add(8)) });
    try { releaseCtrl(h.ctrl); } catch (e) { send({ t: 'log', msg: 'img_release_error level=' + h.level + ' ' + e }); }
  }
  IMG.held = keep;
}

const HOOKS = {
  ProcessOne: [RVA.process_one, function (ctx) { const m = readOutgoing(ctx); if (m) send({ t: 'msg', wall: Date.now(), msg: m }); }],
  RecvForSync: [RVA.recv_for_sync, function (ctx) { for (const m of readIncoming(ctx)) send({ t: 'msg', wall: Date.now(), msg: m }); }],
  // 条目可以是 [地址, onEnter] 或 [地址, { enter, leave }]
  ImgTask: [RVA.img_task, {
    enter(ctx, st) {
      st.mgr = ctx.rcx; st.sp = ctx.r8; st.obj = ctx.r8.readPointer();
      const type = st.obj.isNull() ? 0 : u32(st.obj.add(0x0C));
      st.level = ctx.r9.toUInt32() & 0xffffffff; st.scene = u32(ctx.rsp.add(0x28));
      // 只在"收图路径"注入（level=1 且 scene=0）。界面打开图片时微信自己会发 level=2/3、scene=0xC8/100/260 的
      // 正常下载，若再注入重复任务会并发竞争崩微信（15:42 崩溃就是浏览图片会话时撞上的）
      st.image = type === 3 && st.level === 1 && st.scene === 0 && (!IMG.chats.length || IMG.chats.indexOf(readStr(st.obj.add(0x38))) >= 0);
      if (IMG.verbose) send({ t: 'log', msg: 'imgtask level=' + st.level + ' scene=' + st.scene + ' type=' + type + ' info=' + st.obj + (IMG.nested ? ' (nested)' : '') });
    },
    leave(st) {
      if (!st.image || IMG.nested) return;
      // 同一条消息只补发一次；只补发中图（高清走微信自己的界面路径）
      const k = st.obj.toString();
      if (!IMG.auto || IMG.done[k]) return;
      IMG.done[k] = true;
      IMG.nested = true;
      try {
        const built = buildFullSp(st.obj);
        const h = imgRequest(st.mgr, built.sp, 2);   // level 2 = 中图；任务句柄不释放（见 IMG 上方说明）
        IMG.count++;
        if (IMG.verbose) send({ t: 'log', msg: 'imgreq ok level=2 task=' + h.task + ' fullObj=' + built.obj + ' sub280=' + (built.obj.add(0x280).readPointer().isNull() ? 'null' : 'yes') });
      } catch (e) { send({ t: 'log', msg: 'img_request_error ' + e }); }
      finally { IMG.nested = false; }
      if (Object.keys(IMG.done).length > 512) IMG.done = {};
    },
  }],
};
let DEFAULT_HOOKS = ['ProcessOne', 'RecvForSync', 'ImgTask'];
const listeners = {};

function applyHooks(names) {
  for (const n of Object.keys(listeners)) {
    if (names.indexOf(n) < 0) { try { listeners[n].detach(); } catch (e) {} delete listeners[n]; }
  }
  for (const n of names) {
    if (HOOKS[n] && !listeners[n]) {
      try {
        const h = HOOKS[n], leave = typeof h[1] === 'object' ? h[1].leave : null;
        listeners[n] = Interceptor.attach(base.add(h[0]), {
          onEnter() {
            this.st = {};
            try {
              if (typeof h[1] === 'object') h[1].enter(this.context, this.st); else h[1](this.context);
            } catch (e) { send({ t: 'log', msg: 'hook_error ' + n + ' ' + e }); }
          },
          onLeave() { if (leave) { try { leave(this.st); } catch (e) { send({ t: 'log', msg: 'hook_error ' + n + ' ' + e }); } } },
        });
      } catch (e) { send({ t: 'log', msg: 'hook_error ' + n + ' ' + e }); delete listeners[n]; }
    }
  }
  send({ t: 'log', msg: 'hooks: ' + Object.keys(listeners).join(',') });
  return Object.keys(listeners);
}

function hookKey(addr, tag) {
  Interceptor.attach(addr, {
    onEnter() {
      const bits = this.context.rdx.toUInt32() & 0xffffffff;
      if (bits !== 0x100) return;
      let k;
      try { k = hex(this.context.rcx, 32); } catch (e) { return; }
      if (seenKeys.has(k)) return;
      seenKeys.add(k);
      send({ t: 'key', key: k, src: tag });
    }
  });
}

function install() {
  if (installed || base === null) return;
  installed = true;
  send({ t: 'log', msg: 'installing hooks', base: base.toString() });
  hookKey(base.add(RVA.aesni_set_encrypt_key), 'enc');
  hookKey(base.add(RVA.aesni_set_decrypt_key), 'dec');
  applyHooks(DEFAULT_HOOKS);
  // 只上报不干预；异常处理里不做回溯（栈可能已损坏）
  try { Process.setExceptionHandler(d => { send({ t: 'trace', wall: Date.now(), fn: 'EXCEPTION', type: d.type, addr: d.address.toString(), rip: d.context.rip.toString(), rsp: d.context.rsp.toString() }); return false; }); } catch (e) {}
  send({ t: 'log', msg: 'hooks installed' });
}

// ---- 发送文本（RPC） ----
function utf8Bytes(str) {
  const out = [];
  for (let i = 0; i < str.length; i++) {
    let c = str.charCodeAt(i);
    if (c >= 0xD800 && c <= 0xDBFF && i + 1 < str.length) { const d = str.charCodeAt(++i); c = 0x10000 + ((c - 0xD800) << 10) + (d - 0xDC00); }
    if (c < 0x80) out.push(c);
    else if (c < 0x800) out.push(0xC0 | (c >> 6), 0x80 | (c & 63));
    else if (c < 0x10000) out.push(0xE0 | (c >> 12), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
    else out.push(0xF0 | (c >> 18), 0x80 | ((c >> 12) & 63), 0x80 | ((c >> 6) & 63), 0x80 | (c & 63));
  }
  return out;
}
const keep = [];
function opNew(n) { const f = new NativeFunction(base.add(RVA.op_new), 'pointer', ['uint64']); return f(n); }
// 所有给微信使用的缓冲区都用微信自己的 operator new 分配并永久保留（绝不释放）
function allocWx(n) { const p = opNew(n); p.writeByteArray(new Uint8Array(n)); keep.push(p); return p; }

// MSVC std::string 布局写入。堆字符串：cap = ((len+1+15)&~15)-1，实际分配 cap+1 字节
function setString(p, str) {
  const bytes = utf8Bytes(str); const len = bytes.length;
  if (len < 16) {
    p.writeByteArray(new Uint8Array(16)); p.writeByteArray(new Uint8Array(bytes)); p.add(16).writeU64(len); p.add(24).writeU64(0xF);
  } else {
    const alloc = (len + 1 + 15) & ~15;
    const hb = allocWx(alloc); hb.writeByteArray(new Uint8Array(bytes)); hb.add(len).writeU8(0);
    p.writePointer(hb); p.add(16).writeU64(len); p.add(24).writeU64(alloc - 1);
  }
}

// MSVC std::wstring 布局写入。内联放 8 个 wchar（cap=7）；堆串按 8 个 wchar 对齐，cap ≡ 7 mod 8（与界面构造的对象一致）
function setWString(p, str) {
  const units = []; for (const ch of str) { const c = ch.codePointAt(0); if (c < 0x10000) units.push(c); else units.push(0xD800 + ((c - 0x10000) >> 10), 0xDC00 + (c & 0x3FF)); }
  const len = units.length;
  const fill = (n) => { const u = new Uint16Array(n); u.set(units); return new Uint8Array(u.buffer); };
  if (len < 8) {
    p.writeByteArray(new Uint8Array(16)); p.writeByteArray(fill(8)); p.add(16).writeU64(len); p.add(24).writeU64(7);
  } else {
    const n = (len + 1 + 7) & ~7;
    const hb = allocWx(n * 2); hb.writeByteArray(fill(n));
    p.writePointer(hb); p.add(16).writeU64(len); p.add(24).writeU64(n - 1);
  }
}

const FACTORY = { text: 'factory_text', file: 'factory_base', image: 'factory_image', quote: 'factory_text' };
// 引用回复（2026-12-02 22:45 验证通过）：按界面布局填 optional A / B。
//   之前失败的原因：只填了字段，没有启用 B（+0x248 虚表为空 → 流水线对 B 做虚调用崩溃），以及 B+0x2C0 的 MessageInfo 为空
//   （流水线 ProcessOne → 0x2387950 → 0x38C91A0 → 0xA66580 取 B+0x2C0 后无条件使用 → 读 0x28 崩溃）。
//   refer: {sender, chat, type, subtype, svrid, create_s, create_ms, local_id, content, source, name, alias, title}
function fillQuote(obj, r, to) {
  const N = obj.add(0x1F0), A = N, B = N.add(0x58);
  const getB = new NativeFunction(base.add(RVA.quote_getB), 'pointer', ['pointer']);
  const ensureB = new NativeFunction(base.add(RVA.quote_ensureB), 'pointer', ['pointer', 'pointer']);
  ensureB(N, getB(N));
  if (u32(N.add(0x50)) !== 1 || u32(N.add(0x498)) !== 1 || vtRva(B).toString(16) !== '88f4f68') throw new Error('quote snapshot not engaged');
  const U = (v) => uint64(String(v || 0));
  // A：被引用消息的标识
  setString(A.add(0x00), r.chat || to);
  A.add(0x20).writeU64(U(r.create_s).add(U(r.local_id).shl(32)));
  A.add(0x28).writeU64(U(r.create_ms));
  if (r.uuid) setString(A.add(0x30), r.uuid);
  // B：引用快照
  B.add(0x08).writeU32(r.type || 1); B.add(0x0C).writeU32(r.subtype || 0);
  setString(B.add(0x10), r.sender || ''); setString(B.add(0x30), r.chat || to);
  setString(B.add(0x50), r.sender || ''); setString(B.add(0x70), r.chat || to);
  B.add(0x90).writeU64(U(r.local_id).shl(32).or(0x64));     // {低 32 = 0x64, 高 32 = local_id}，与界面对象一致
  B.add(0xB8).writeU64(U(r.svrid));
  B.add(0xC8).writeU64(U(r.create_ms));
  B.add(0xD0).writeU64(U(r.create_s)); B.add(0xD4).writeU32(2);
  // 引用图片时界面把快照正文留空（原图 XML 只放在下面的 MessageInfo 里）；引用文件时快照正文是 appmsg XML
  setString(B.add(0xE0), (r.type === 3 || r.type === '3') ? '' : (r.content || '')); setString(B.add(0x100), r.source || '');
  if (r.title) setString(B.add(0x1A8), r.title);
  setString(B.add(0x2D0), r.name || '');
  if (r.alias) setString(B.add(0x330), r.alias);
  // 媒体引用：界面对象在 B+0x2A0/+0x2B0 还挂着"文件信息对象"等两个子对象；发送流水线对它们只做空判断和
  // dynamic_cast（0xA2F350），为空即走和文本引用相同的分支，<refermsg> 从 MessageInfo 取内容（2026-12-02 23:45 实测一致）。
  // B+0x2C0：被引用消息的 MessageInfo（共享指针，必须存在）。按 0xAD2323 处的原生 make_shared 序列手工构造
  const blk = allocWx(0x2F0);
  blk.writePointer(base.add(RVA.info_ctrl_vtable)); blk.add(8).writeU32(1); blk.add(0xC).writeU32(1);
  const mi = blk.add(0x10);
  new NativeFunction(base.add(RVA.info_ctor), 'pointer', ['pointer'])(mi);
  if (vtRva(mi) !== VT.info) throw new Error('bad MessageInfo');
  mi.add(0x0C).writeU32(r.type || 1); mi.add(0x10).writeU32(r.subtype || 0);
  setString(mi.add(0x18), r.sender || ''); setString(mi.add(0x38), r.chat || to); setString(mi.add(0x58), r.sender || '');
  mi.add(0x148).writeU64(U(r.svrid)); mi.add(0x150).writeU64(U(r.create_ms));
  mi.add(0x160).writeU32(r.create_s || 0); mi.add(0x168).writeU32(2);
  setString(mi.add(0x180), r.content || ''); setString(mi.add(0x1C0), r.source || '');
  B.add(0x2C0).writePointer(mi); B.add(0x2C8).writePointer(blk);
}
// 按界面布局构造消息对象。kind: text(默认) | file | image | quote；返回 {obj, ctrl}
//   text : +0x758 正文, +0x778 @列表
//   file : 类型 49/6, +0x120 路径(w), +0x1A8 文件名, +0x1C8 大小, +0xD0=1
//   image: 类型 3,   同 file 的媒体字段（图片类尾部字段保持构造函数默认值，与界面对象一致）
//   quote: 文本类, 类型 49/57, +0x758 回复正文, 另按 refer 填引用快照（见 fillQuote）
function buildMessage(opts) {
  const kind = FACTORY[opts.kind] ? opts.kind : 'text';
  const factory = new NativeFunction(base.add(RVA[FACTORY[kind]]), 'pointer', ['pointer']);
  const sp = allocWx(16);
  factory(sp);
  const obj = sp.readPointer(), ctrl = sp.add(8).readPointer();
  if (obj.isNull() || ctrl.isNull()) throw new Error('factory returned null');
  setString(obj.add(0xB0), opts.to);
  // 类型默认值与界面一致：文本 1，文件 49/6，图片 3，引用 49/57
  const defType = kind === 'file' ? 49 : kind === 'image' ? 3 : kind === 'quote' ? 49 : 1;
  const defSub = kind === 'file' ? 6 : kind === 'quote' ? 57 : 0;
  obj.add(0x118).writeU32(opts.type || defType);
  obj.add(0x11C).writeU32(opts.subtype || defSub);
  if (kind === 'text' || kind === 'quote') {
    setString(obj.add(0x758), opts.text || '');
    if (opts.at) setString(obj.add(0x778), opts.at);
    if (kind === 'quote') {
      const r = opts.refer || {};
      if (!r.svrid || !r.sender) throw new Error('quote needs refer.svrid and refer.sender');
      fillQuote(obj, r, opts.to);
    }
  } else {
    setWString(obj.add(0x120), String(opts.path || '').replace(/\\/g, '/'));
    setString(obj.add(0x1A8), opts.name || String(opts.path || '').replace(/\\/g, '/').split('/').pop());
    obj.add(0x1C8).writeU64(uint64(String(opts.size || 0)));
    obj.add(0xD0).writeU64(1);
  }
  for (const f of (opts.fields || [])) {
    if (f[1] === 's') setString(obj.add(f[0]), f[2]);
    else if (f[1] === 'w') setWString(obj.add(f[0]), f[2]);
    else if (f[1] === 'u32') obj.add(f[0]).writeU32(f[2] >>> 0);
    else if (f[1] === 'u64') obj.add(f[0]).writeU64(uint64(String(f[2])));
  }
  return { obj: obj, ctrl: ctrl };
}

rpc.exports = {
  ready() { return installed; },
  base() { return base ? base.toString() : null; },
  sethooks(args) { const names = Array.isArray(args) ? args : (args && args.names) || []; return applyHooks(names); },
  hooks() { return Object.keys(listeners); },
  // 通用发送：构造消息对象 → 按 fields 设置任意字段（[偏移, 类型 s/w/u32/u64, 值]）→ 列表工厂 → create_param2 → send_message
  // kind=text|file|image|quote；file/image 需要 path（本地文件），可省略 type/subtype/size（默认按界面：文件 49/6、图片 3，大小由客户端传）
  // quote 需要 text 与 refer（被引用消息字段，见 fillQuote）
  sendobj(opts) {
    const { obj, ctrl } = buildMessage(opts);
    const mkList = new NativeFunction(base.add(RVA.list_factory), 'pointer', ['pointer', 'pointer', 'pointer', 'uint8']);
    const mkParams = new NativeFunction(base.add(RVA.create_param2), 'pointer', ['pointer', 'pointer', 'pointer', 'pointer', 'pointer', 'pointer']);
    const items = allocWx(16); items.writePointer(obj); items.add(8).writePointer(ctrl);
    const vec = allocWx(0x18); vec.writePointer(items); vec.add(8).writePointer(items.add(16)); vec.add(0x10).writePointer(items.add(16));
    const fnobj = allocWx(0x58);
    mkList(NULL, fnobj, vec, 1);
    const listObj = fnobj.add(0x38).readPointer();
    if (listObj.isNull() || !listObj.readPointer().equals(base.add(RVA.list_vtable))) throw new Error('bad list object');
    const mkCallable = (vtRva) => { const o = allocWx(0x40); o.writePointer(base.add(vtRva)); o.add(0x38).writePointer(o); return o; };
    const A = mkCallable(RVA.cb_a_vtable), B = mkCallable(RVA.cb_b_vtable), C = allocWx(0x40), buf = allocWx(16), empty = allocWx(16);
    const params = allocWx(0xE8);
    mkParams(params, A, B, C, buf, empty);
    if (opts.dry) return { obj: obj.toString(), ctrl: ctrl.toString(), list: listObj.toString(), params: params.toString() };
    const sendMsg = new NativeFunction(base.add(RVA.send_message), 'uint64', ['pointer', 'pointer']);
    const r = sendMsg(listObj, params);
    return { ret: r.toString(), obj: obj.toString(), list: listObj.toString() };
  },
  // 发送文本 / @：sendobj 的特例（保留旧名字，client.send_text 在用）
  sendtext2(opts) { return rpc.exports.sendobj(opts); },
  // 图片下载配置：auto = 0 不补发 / 1 中图（>1 按中图处理：高清在收图路径会崩，见 IMG 上方说明）
  imgcfg(a) {
    a = a || {};
    if (a.auto !== undefined) IMG.auto = Number(a.auto);
    if (a.verbose !== undefined) IMG.verbose = !!a.verbose;
    if (a.chats !== undefined) IMG.chats = Array.isArray(a.chats) ? a.chats.map(String) : [];
    return { auto: IMG.auto, verbose: !!IMG.verbose, chats: IMG.chats, scene: IMG.scene, opt: IMG.opt, count: IMG.count };
  },
  // 网关把 RPC 参数整体作为一个 dict 传入：readmem({addr, n}) 或 readmem(addr, n) 都支持
  readmem(a, n) { const addr = (a && a.addr !== undefined) ? a.addr : a; const size = (a && a.n !== undefined) ? a.n : n; return hex(ptr(addr), size); },
  readptr(addr) { return ptr(addr).readPointer().toString(); },
  // 图片缓存（attach/<md5(会话)>/<yyyy-mm>/Img/*.dat，V2 加密）的账号级密钥：只读内存，不调用微信函数
  //   reg = [base+0xB2EBA50]，账号对象 = [reg+0x68]（取法同 0x42010）
  //   密钥串 = 账号对象 +0x278 的 std::string 逐字节异或内置常量 K32（0x33D040），共 32 个十六进制字符；AES-128 密钥 = 前 16 字节
  //   XOR 字节 = 账号对象 +0x40 处 dword 的低 8 位（虚表 [0x10] → 0x33C660，0x33CE30 归一化）
  imgkey() {
    const K32 = [0x90, 0x10, 0xcc, 0xac, 0xe2, 0x97, 0x7c, 0x8e, 0x33, 0x72, 0x9d, 0x47, 0x4c, 0xa4, 0x32, 0xba,
                 0xdf, 0x5e, 0x6a, 0x3a, 0x10, 0x4a, 0x16, 0x2c, 0x41, 0x9b, 0xe4, 0xc2, 0xa9, 0x9b, 0x10, 0x01];
    const reg = base.add(0xB2EBA50).readPointer();
    if (reg.isNull()) throw new Error('no service registry');
    const obj = reg.add(0x68).readPointer();
    if (obj.isNull()) throw new Error('not logged in (no account object)');
    const size = obj.add(0x278 + 0x10).readU32(), cap = obj.add(0x278 + 0x18).readU32();
    if (size < 0x10 || size > 0x100 || size > cap) throw new Error('unexpected key material size ' + size);
    const data = cap < 0x10 ? obj.add(0x278) : obj.add(0x278).readPointer();
    const raw = new Uint8Array(data.readByteArray(size));
    let key = '';
    for (let i = 0; i < size; i++) key += String.fromCharCode(raw[i] ^ K32[i % 32]);
    const v = obj.add(0x40).readU32();
    let x = v & 0xff;
    if (x === 0) x = (v >>> 1) & 0xff;
    if (x === 0) x = (v >>> 2) & 0xff;
    if (x === 0) x = (v >>> 3) & 0xff;
    return { key: key, xor: x };
  },
};

function tryInstall() {
  if (installed) return;
  const m = Process.findModuleByName('Weixin.dll');
  if (m) { base = m.base; install(); return; }
  setTimeout(tryInstall, 5);
}
tryInstall();
