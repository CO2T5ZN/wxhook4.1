// 真实窗口的 DOM 断言：通过远程调试协议连上正在运行的客户端，读取页面事实做断言（不依赖截图）。
//
// 用法：先启动客户端并打开调试端口，再运行各个场景脚本（accept_nospawn.mjs / accept_pages.mjs / accept_dialogs.mjs / accept_window.mjs / accept_real.mjs）：
//   node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion . --remote-debugging-port=9333 --remote-allow-origins=*
// 调试端口默认 9333，可用环境变量 WXHOOK_DEBUG_PORT 更换。
// 用户自己的客户端可能正开着：验证实例要另起炉灶，否则会撞上单实例锁、还会把用户正在看的界面弄坏（重新构建会替换它要加载的文件）：
//   corepack pnpm exec electron-vite build --outDir .verify-out
//   WXHOOK_CLIENT_NO_SPAWN=1 WXHOOK_CLIENT_USER_DATA=<一个独立目录> node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion .verify-out/main/index.js --remote-debugging-port=9333 --remote-allow-origins=*
// 那两个 Chromium 参数不能省：窗口被别的窗口完全挡住时页面会暂停动画帧，弹窗会卡在关闭动画的中途，脚本就挂住了。
// 托盘场景（accept_tray.mjs）还要多两个：WXHOOK_CLIENT_DEBUG_HOOKS=1 和 --inspect=9229（主进程的调试端口），见那个脚本开头。
// 约定：每个断言都是"从页面读到的事实"，失败时打印读了什么、期望什么。

import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const PORT = Number(process.env.WXHOOK_DEBUG_PORT) || 9333

/** 一条调试协议连接：send 发命令，onEvent 收通知，closed 在对端关闭连接时兑现 */
function openSocket(url, onEvent = () => {}) {
  const ws = new WebSocket(url)
  const pending = new Map()
  let seq = 0
  let markOpened
  let markClosed
  const opened = new Promise((resolve, reject) => {
    markOpened = resolve
    ws.onerror = () => reject(new Error(`连不上调试端口：${url}`))
  })
  const closed = new Promise((resolve) => {
    markClosed = resolve
  })
  ws.onopen = () => markOpened()
  ws.onmessage = (message) => {
    const msg = JSON.parse(message.data)
    if (msg.id) {
      const waiter = pending.get(msg.id)
      pending.delete(msg.id)
      if (msg.error) waiter.reject(new Error(msg.error.message))
      else waiter.resolve(msg.result)
      return
    }
    onEvent(msg)
  }
  ws.addEventListener('close', () => {
    markClosed()
    for (const waiter of pending.values()) waiter.reject(new Error('调试连接已关闭（客户端退出了？）'))
    pending.clear()
  })
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const id = ++seq
      pending.set(id, { resolve, reject })
      ws.send(JSON.stringify({ id, method, params }))
    })
  return { opened, closed, send, close: () => ws.close() }
}

export async function connect(port = PORT) {
  const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  const target = list.find((item) => item.type === 'page' && !item.url.startsWith('devtools://'))
  if (!target) throw new Error(`调试端口 ${port} 上没有找到页面：${JSON.stringify(list.map((t) => t.url))}`)
  const problems = []
  /** 页面收到的失败响应（HTTP 状态 ≥ 400）：{ method, path, status }。脚本故意触发的失败不算页面问题，要和预期比对 */
  const httpErrors = []
  const requests = new Map()
  const page = openSocket(target.webSocketDebuggerUrl, (msg) => {
    if (msg.method === 'Runtime.exceptionThrown') {
      problems.push(`未捕获异常：${msg.params.exceptionDetails.exception?.description ?? msg.params.exceptionDetails.text}`)
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      problems.push(`控制台错误：${msg.params.args.map((a) => a.value ?? a.description ?? '').join(' ')}`)
    } else if (msg.method === 'Network.requestWillBeSent') {
      requests.set(msg.params.requestId, msg.params.request.method)
    } else if (msg.method === 'Network.responseReceived' && msg.params.response.status >= 400) {
      const url = new URL(msg.params.response.url)
      httpErrors.push({ method: requests.get(msg.params.requestId) ?? '?', path: url.pathname, status: msg.params.response.status })
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') {
      // "Failed to load resource" 是失败响应的另一种记录方式，已经记在 httpErrors 里
      if (!/^Failed to load resource/.test(msg.params.entry.text)) problems.push(`页面错误：${msg.params.entry.text}`)
    }
  })
  await page.opened
  await page.send('Runtime.enable')
  await page.send('Log.enable')
  await page.send('Network.enable')

  /** 在页面里执行表达式并取回结果（支持返回 Promise） */
  const evaluate = async (expression) => {
    const result = await page.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text)
    }
    return result.result.value
  }
  return {
    evaluate,
    problems,
    httpErrors,
    /** 调试端口（窗口状态要靠它认出是哪一个客户端实例） */
    port,
    /** 直接发页面级的调试协议命令（截图等少数场景要用） */
    send: page.send,
    /** 客户端退出（连接被对端关闭）时兑现 */
    closed: page.closed,
    close: page.close
  }
}

/** 主进程调试端口的默认值（客户端用 --inspect=<port> 启动时才有），可用环境变量 WXHOOK_MAIN_PORT 更换 */
const MAIN_PORT = Number(process.env.WXHOOK_MAIN_PORT) || 9229

/** 连上主进程的调试端口（客户端带 --inspect=<port> 和 WXHOOK_CLIENT_DEBUG_HOOKS=1 启动）：在主进程里执行表达式，返回结果的值 */
export async function connectMain(port = MAIN_PORT) {
  const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json()
  const target = list.find((item) => item.webSocketDebuggerUrl)
  if (!target) throw new Error(`主进程调试端口 ${port} 上没有可连的目标：${JSON.stringify(list)}`)
  const socket = openSocket(target.webSocketDebuggerUrl)
  await socket.opened
  const evaluate = async (expression) => {
    const result = await socket.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text)
    }
    return result.result.value
  }
  return { evaluate, close: socket.close }
}

const WINSTATE_PS1 = fileURLToPath(new URL('./winstate.ps1', import.meta.url))
const WINICON_PS1 = fileURLToPath(new URL('./winicon.ps1', import.meta.url))
const HTTEST_PS1 = fileURLToPath(new URL('./httest.ps1', import.meta.url))

/** 跑一个问操作系统的 PowerShell 脚本，返回它打印的内容。脚本出错时以非 0 退出（抛异常），它的报错文字不往控制台刷 */
function ps1(file, args) {
  return execFileSync('pwsh', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', file, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim()
}

/** 窗口当前的状态：{ pid, handle, visible, minimized, maximized, dpi, left, top, width, height }。窗口收进托盘后也能查到 */
export function windowState(page) {
  return JSON.parse(ps1(WINSTATE_PS1, ['-Port', String(page.port)]))
}

/** 验证实例的每个顶层窗口：[{ handle, class, title, visible, width, height }]，它弹出的系统对话框也在里面 */
export function windowsOf(page) {
  return JSON.parse(ps1(WINSTATE_PS1, ['-Port', String(page.port), '-Windows']))
}

/** 关掉验证实例正显示的系统对话框（等同点它的"取消"）。关上了返回 true，没有对话框返回 false */
export function dismissDialog(page) {
  try {
    return ps1(WINSTATE_PS1, ['-Port', String(page.port), '-DismissDialog']) === 'dismissed'
  } catch {
    return false // 脚本在没有对话框时以非 0 退出
  }
}

/** 窗口实际持有的图标（WM_GETICON）：{ dpi, big, small }，各带尺寸和几个取样点的颜色 [r, g, b, a]。out：把图标放大 8 倍存成 PNG 的目录 */
export function windowIcons(page, out) {
  return JSON.parse(ps1(WINICON_PS1, ['-Port', String(page.port), ...(out ? ['-Out', out] : [])]))
}

/** 问操作系统：这些点（离右缘/上缘的物理像素偏移）会被当成什么。HTCAPTION=标题栏拖动区，HTCLIENT=页面内容。
 *  调试协议的合成输入绕过系统命中测试，"按钮区域被当成标题栏"这类问题只有这里能暴露。 */
export function hitTests(page, points) {
  return JSON.parse(ps1(HTTEST_PS1, ['-Hwnd', String(windowState(page).handle), '-Points', points.map(([dx, dy]) => `${dx},${dy}`).join(';')]))
}

/** 把最小化 / 最大化的窗口恢复成普通状态：操作系统直接改，不经过界面上的按钮（最小化后点不到界面上的任何东西） */
export function restoreWindow(page) {
  return JSON.parse(ps1(WINSTATE_PS1, ['-Port', String(page.port), '-Restore']))
}

/** 等页面里的条件成立：expression 是一段返回布尔值的表达式 */
export async function until(page, expression, timeoutMs = 20000, label = expression) {
  const deadline = Date.now() + timeoutMs
  let last
  while (Date.now() < deadline) {
    last = await page.evaluate(expression)
    if (last) return true
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`等待超时（${timeoutMs}ms）：${label}；最后一次读到 ${JSON.stringify(last)}`)
}

const AT_MAIN_OR_GUIDE = `location.hash.startsWith('#/main') || Boolean(document.querySelector('[data-testid^="guide-"]'))`

/**
 * 启动流程：环境检测通过后应用停在启动页，等用户点"立即开始"才启动两个进程、进入主界面。
 * 这个函数替用户点这一下——出现按钮就点，然后等到进入主界面或出现引导为止。
 * 想先断言"停在启动页"的调用方，自己先等按钮出现、断言完，再调用它。
 */
export async function enterWhenReady(page, timeoutMs = 120000) {
  const deadline = Date.now() + timeoutMs
  for (;;) {
    const left = deadline - Date.now()
    if (left <= 0) throw new Error('等待超时：没有进入主界面，也没有出现引导或"立即开始"按钮')
    await until(page, `${AT_MAIN_OR_GUIDE} || Boolean(document.querySelector('[data-testid="start-now"]'))`, left, '进入主界面、出现引导或出现"立即开始"')
    if (await page.evaluate(AT_MAIN_OR_GUIDE)) return
    await page.evaluate(`document.querySelector('[data-testid="start-now"]').click(), true`)
  }
}

/** 截一块区域存成 PNG（给人核对样式用；断言仍然以 DOM 事实为准）。clip：{ x, y, width, height, scale? }，不带就截整个页面；scale 放大倍数，看细节用。 */
export async function screenshot(page, file, clip) {
  const { writeFile } = await import('node:fs/promises')
  const { data } = await page.send('Page.captureScreenshot', {
    format: 'png',
    ...(clip ? { clip: { ...clip, scale: clip.scale ?? 1 } } : {})
  })
  await writeFile(file, Buffer.from(data, 'base64'))
}

/** 读页面上某一点的颜色（截图后取这个像素）：用来断言"悬停时才看得见"这类样式。坐标是页面的 CSS 像素。 */
export async function pixelAt(page, x, y) {
  const { data } = await page.send('Page.captureScreenshot', { format: 'png', clip: { x, y, width: 1, height: 1, scale: 1 } })
  return page.evaluate(`(async () => {
    const img = new Image()
    await new Promise((resolve, reject) => { img.onload = resolve; img.onerror = reject; img.src = 'data:image/png;base64,${data}' })
    const canvas = document.createElement('canvas')
    canvas.width = img.width
    canvas.height = img.height
    const ctx = canvas.getContext('2d')
    ctx.drawImage(img, 0, 0)
    return Array.from(ctx.getImageData(Math.floor(img.width / 2), Math.floor(img.height / 2), 1, 1).data).slice(0, 3)
  })()`)
}

/** 把鼠标移到页面的某个位置（调试协议的合成鼠标事件，不动用户真实的鼠标指针） */
export function moveMouse(page, x, y) {
  return page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y })
}

/** 往输入框里打字。Element Plus 的 v-model 监听原生 input 事件，所以要先改 value 再派发事件。 */
export async function typeInto(page, selector, value) {
  await page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    if (!el) throw new Error('找不到输入框 ' + ${JSON.stringify(selector)})
    const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)})
    el.dispatchEvent(new Event('input', { bubbles: true }))
    return true
  })()`)
}

/** 改日期 / 时间选择框里的文字：Element Plus 在 change 事件里解析输入 */
export async function change(page, selector, value) {
  await page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    if (!el) throw new Error('找不到输入框 ' + ${JSON.stringify(selector)})
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(el, ${JSON.stringify(value)})
    el.dispatchEvent(new Event('input', { bubbles: true }))
    el.dispatchEvent(new Event('change', { bubbles: true }))
    return true
  })()`)
}

/** 勾选 / 取消勾选一个原生复选框（v-model 监听 change 事件） */
export async function check(page, selector, checked = true) {
  await page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    if (!el) throw new Error('找不到复选框 ' + ${JSON.stringify(selector)})
    el.checked = ${checked ? 'true' : 'false'}
    el.dispatchEvent(new Event('change', { bubbles: true }))
    return true
  })()`)
}

/** 弹窗（或任意元素）此刻是否显示：没渲染或被隐藏都算不显示 */
export const shown = (selector) => `Boolean(document.querySelector(${JSON.stringify(selector)})?.offsetParent)`

export function reporter() {
  const results = []
  return {
    check(name, ok, detail) {
      results.push({ name, ok: Boolean(ok), detail })
      console.log(`${ok ? '通过' : '失败'}  ${name}${ok ? '' : `  → 读到 ${JSON.stringify(detail)}`}`)
    },
    summary() {
      const failed = results.filter((r) => !r.ok)
      console.log(`\n断言 ${results.length} 条，通过 ${results.length - failed.length} 条，失败 ${failed.length} 条`)
      return failed.length === 0
    }
  }
}

/** 页面里常用的读取，返回一个对象方便断言 */
export const PAGE_FACTS = `(() => {
  const text = (sel) => document.querySelector(sel)?.textContent?.replace(/\\s+/g, ' ').trim() ?? null
  const all = (sel) => Array.from(document.querySelectorAll(sel))
  return {
    hash: location.hash,
    title: document.title,
    phase: document.querySelector('[data-testid="startup"]')?.dataset.phase ?? null,
    envRows: all('[data-testid^="env-"]').filter((el) => /^env-(dir|version|process|updater|data)$/.test(el.dataset.testid)).map((el) => ({ id: el.dataset.testid, cls: el.className, text: el.textContent.replace(/\\s+/g, ' ').trim() })),
    guides: all('[data-testid^="guide-"]').map((el) => el.dataset.testid),
    procPills: all('[data-testid^="proc-pill-"]').map((el) => ({ id: el.dataset.testid, cls: el.className, text: el.textContent.trim() })),
    capSteps: all('[data-testid^="cap-step-"]').map((el) => ({ id: el.dataset.testid, cls: el.className, text: el.textContent.replace(/\\s+/g, ' ').trim() })),
    capLog: all('[data-testid="cap-log"] .clog-line').map((el) => el.textContent.trim()),
    capDone: Boolean(document.querySelector('[data-testid="cap-done"]')),
    shell: Boolean(document.querySelector('[data-testid="shell"]')),
    rail: all('.rail-item').map((el) => ({ text: el.textContent.trim(), active: el.classList.contains('active') })),
    h1: text('.appbar h1'),
    banners: all('.banner').map((el) => el.dataset.testid ?? el.className),
    statusbar: Object.fromEntries(['st-weixin', 'st-connector', 'st-server', 'st-keys', 'st-queue'].map((id) => [id, { text: text('[data-testid="' + id + '"]'), cls: document.querySelector('[data-testid="' + id + '"]')?.className ?? '' }])),
    tables: all('[data-testid$="-table"]').map((el) => ({ id: el.dataset.testid, rows: el.querySelectorAll('tbody tr').length })),
    dialogs: all('.el-dialog').filter((el) => el.offsetParent !== null).map((el) => el.textContent.replace(/\\s+/g, ' ').trim().slice(0, 80)),
    bridge: typeof window.wxhook === 'object' ? Object.keys(window.wxhook) : null,
    bodyText: document.body.innerText.replace(/\\s+/g, ' ').slice(0, 300)
  }
})()`
