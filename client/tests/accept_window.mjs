// 场景四：自绘标题栏的窗口按钮。窗口没有系统标题栏，最小化 / 最大化 / 关闭由界面右上角的三个按钮负责，
// 这里实际点一遍，并核对悬停样式。最后一个用例会让客户端退出（点"关闭"只是收进托盘，之后再请主进程退出），
// 所以这个场景要放在最后跑，或者单独起一个客户端。
// 窗口的最大化 / 最小化状态是问操作系统得到的（tests/winstate.ps1），不只看界面自己的说法。
// 设置 WXHOOK_NATIVE_INPUT=1 时，还会用真实鼠标点两下（tests/native_click.ps1，会短暂占用真实光标）：
// 调试协议的合成点击绕过系统命中测试，"按钮区域被当成标题栏"那类问题（STATUS 8.12）只有真实点击能暴露。
//
// 用法：先按 accept_pages.mjs 开头的方式起客户端，再运行：
//   node tests/accept_window.mjs
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { connect, enterWhenReady, hitTests, reporter, restoreWindow, until, windowState } from './cdp.mjs'

const NATIVE_CLICK_PS1 = fileURLToPath(new URL('./native_click.ps1', import.meta.url))
const nativeClick = (action, dx, dy) =>
  execFileSync('pwsh', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', NATIVE_CLICK_PS1, '-Hwnd', String(windowState(page).handle), '-Action', action, '-Dx', String(dx), '-Dy', String(dy)], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })

const page = await connect()
const report = reporter()
const click = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)}).click(), true`)
const isMaximized = () => page.evaluate(`window.wxhook.window.isMaximized()`)
const buttonState = () => page.evaluate(`document.querySelector('[data-testid="win-max"]')?.dataset.state ?? null`)
const viewport = () => page.evaluate(`[window.innerWidth, window.innerHeight]`)

/** 在脚本这边轮询（问的是调试协议，不是页面里的表达式，所以不能用 until） */
async function waitFor(probe, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await probe()) return true
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  throw new Error(`等待超时（${timeoutMs}ms）：${label}`)
}

/** 把鼠标移到一个窗口按钮上（on=false 时移开），等过渡走完，读它此刻的底色和图标颜色 */
async function hover(id, on = true) {
  const point = await page.evaluate(`(() => { const r = document.querySelector('[data-testid="${id}"]').getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) } })()`)
  await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: on ? point.x : point.x - 400, y: on ? point.y : point.y + 300 })
  await new Promise((resolve) => setTimeout(resolve, 300))
  return page.evaluate(`(() => { const el = document.querySelector('[data-testid="${id}"]'); const cs = getComputedStyle(el); return { hover: el.matches(':hover'), bg: cs.backgroundColor, color: cs.color } })()`)
}

/** 两个 rgb()/rgba() 颜色叠在 base 上的色差（三个通道差的和）：用来判断"悬停的底色看不看得出来" */
function colorGap(bg, base) {
  const parse = (text) => (text.match(/[\d.]+/g) ?? []).map(Number)
  const [r1, g1, b1, a1 = 1] = parse(bg)
  const [r2, g2, b2] = parse(base)
  return Math.abs((r1 - r2) * a1) + Math.abs((g1 - g2) * a1) + Math.abs((b1 - b2) * a1)
}

try {
  await enterWhenReady(page, 120000)
  report.check('刚打开时窗口是普通状态，按钮显示"最大化"', (await isMaximized()) === false && (await buttonState()) === 'maximize', { maximized: await isMaximized(), state: await buttonState(), window: await windowState(page) })

  // 悬停样式：最小化 / 最大化要有看得出来的底色变化（关闭按钮是红底白图标）。
  // 曾经用的是 8% 透明度的青色，和标题栏只差几十个色阶，等于没有悬停效果——这里按"色差至少 60"来把关。
  const bar = await page.evaluate(`getComputedStyle(document.querySelector('.titleband')).backgroundColor`)
  for (const [id, name] of [['win-min', '最小化'], ['win-max', '最大化']]) {
    const idle = await hover(id, false)
    const over = await hover(id)
    report.check(`${name}按钮：悬停时有看得出来的底色变化，图标也变深`, over.hover && !idle.hover && colorGap(over.bg, bar) >= 60 && over.color !== idle.color, { idle, over, bar, gap: colorGap(over.bg, bar) })
  }
  const closeOver = await hover('win-close')
  report.check('关闭按钮：悬停时是红底白图标', closeOver.hover && closeOver.bg === 'rgb(186, 26, 26)' && closeOver.color === 'rgb(255, 255, 255)', closeOver)
  await hover('win-close', false)

  const before = await viewport()
  await click('[data-testid="win-max"]')
  await until(page, `window.wxhook.window.isMaximized()`, 5000, '窗口最大化')
  const maximizedNow = await windowState(page)                    // 问操作系统，不只信界面自己的说法
  report.check('点"最大化"：窗口最大化，按钮变成"还原"', (await buttonState()) === 'restore' && maximizedNow.maximized === true && !maximizedNow.minimized, { state: await buttonState(), window: maximizedNow })
  const after = await viewport()
  report.check('最大化后窗口变大', after[0] > before[0] && after[1] > before[1], { before, after })
  const closeRect = await page.evaluate(`(() => { const r = document.querySelector('[data-testid="win-close"]').getBoundingClientRect(); return { right: Math.round(r.right), top: Math.round(r.top), inner: window.innerWidth } })()`)
  report.check('最大化后窗口按钮仍贴着右上角', closeRect.right === closeRect.inner && closeRect.top === 0, closeRect)

  await click('[data-testid="win-max"]')
  // isMaximized() 返回的是 Promise：要先 await 再取反，直接 !Promise 永远是 false
  await until(page, `(async () => !(await window.wxhook.window.isMaximized()))()`, 5000, '窗口还原')
  const restoredState = await windowState(page)
  report.check('再点一次"还原"：窗口回到普通状态，按钮变回"最大化"', (await buttonState()) === 'maximize' && !restoredState.maximized && !restoredState.minimized, { state: await buttonState(), window: restoredState })
  const restored = await viewport()
  report.check('还原后窗口大小和原来一样', restored[0] === before[0] && restored[1] === before[1], { before, restored })

  await click('[data-testid="win-min"]')
  await waitFor(async () => (await windowState(page)).minimized === true, 5000, '窗口最小化')
  report.check('点"最小化"：窗口收起', true)
  restoreWindow(page)                        // 操作系统直接恢复，不经过界面（最小化后点不到界面上的任何东西）
  await waitFor(async () => { const s = await windowState(page); return !s.minimized && !s.maximized }, 5000, '窗口恢复')
  await new Promise((resolve) => setTimeout(resolve, 400))
  report.check('恢复后界面还在原处', (await page.evaluate(`location.hash`)).startsWith('#/main') && (await buttonState()) === 'maximize', { hash: await page.evaluate(`location.hash`), state: await buttonState() })

  // ---- 系统命中测试：真实鼠标的点击落在哪由它决定（8.12：按钮区域曾被当成标题栏拖动区，
  //      页面断言和调试协议的合成点击全都测不出来）----
  const hits = hitTests(page, [[320, 18], [115, 18], [69, 18], [23, 18]])
  report.check(
    '系统的命中测试：三个窗口按钮是页面内容（HTCLIENT），顶栏其余部分是拖动区（HTCAPTION）',
    hits[0].name === 'HTCAPTION' && hits.slice(1).every((h) => h.name === 'HTCLIENT'),
    hits
  )
  if (process.env.WXHOOK_NATIVE_INPUT === '1') {
    // 从后台脚本发起的第一次点击可能只用于把窗口激活（被系统吃掉），没生效就再点一次
    const nativeClickUntil = async (action, dx, dy, probe, label) => {
      for (let attempt = 1; attempt <= 2; attempt++) {
        nativeClick(action, dx, dy)
        try {
          await waitFor(probe, 4000, label)
          return true
        } catch {
          if (attempt === 2) throw new Error(`${label}（两次尝试都无效）`)
        }
      }
      return false
    }
    await nativeClickUntil('click', 115, 18, async () => (await windowState(page)).minimized === true, '原生点击最小化')
    report.check('真实鼠标点"最小化"：窗口收起', true)
    restoreWindow(page)
    await waitFor(async () => { const s = await windowState(page); return !s.minimized && !s.maximized }, 5000, '窗口恢复')
    await new Promise((resolve) => setTimeout(resolve, 400))
    await nativeClickUntil('dblclick', 320, 18, async () => (await windowState(page)).maximized === true, '原生双击顶栏最大化')
    report.check('真实鼠标双击顶栏：窗口最大化', (await windowState(page)).maximized === true)
    await nativeClickUntil('click', 69, 18, async () => !(await windowState(page)).maximized, '原生点击"还原"')
    report.check('真实鼠标点"还原"：窗口回到普通状态', !(await windowState(page)).maximized)
    await new Promise((resolve) => setTimeout(resolve, 400))
  }

  report.check('到这一步页面没有未捕获异常 / 控制台错误', page.problems.length === 0, page.problems)

  // 点"关闭"不是退出：窗口收进托盘，程序还在（收进托盘之后的来龙去脉见 accept_tray.mjs）。
  // 这里确认窗口收起、页面还连得上，再请主进程退出
  await click('[data-testid="win-close"]')
  await waitFor(async () => (await windowState(page)).visible === false, 5000, '窗口收进托盘')
  report.check('点"关闭"：窗口收起（收进托盘），程序还在', (await page.evaluate(`document.visibilityState`)) === 'hidden')
  await page.evaluate(`window.wxhook.app.quit().catch(() => true), true`)
  await Promise.race([page.closed, new Promise((_, reject) => setTimeout(() => reject(new Error('10 秒内客户端还没有退出')), 10000))])
  report.check('退出：客户端结束', true)
} catch (e) {
  report.check('脚本执行中断：' + (e instanceof Error ? e.message : String(e)), false, e instanceof Error ? e.stack.split('\n').slice(0, 3) : e)
} finally {
  try {
    page.close()
  } catch {
    // 客户端已经退出时连接早就断了
  }
}
process.exit(report.summary() ? 0 : 1)
