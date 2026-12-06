// 场景五：程序图标与托盘。
//   1. 程序图标：界面里的（启动页 56px、侧边栏 22px）和窗口实际持有的（任务栏 / Alt + Tab 用的那份，问操作系统）
//   2. 点"关闭"不是退出：窗口收进托盘，程序还在；再启动一次会把窗口找回来
//   3. 托盘右键菜单的"退出"：界面里弹确认框，取消什么都不发生，确定才退出
//   4. 界面来不及应答（页面卡住、还没加载好）：3 秒后改用系统的确认框，页面缓过来后也不再补弹一个
// 托盘菜单本身是系统的菜单，自动化里点不到。所以客户端要带联调开关 WXHOOK_CLIENT_DEBUG_HOOKS=1 和主进程调试端口
// --inspect=9229 启动，本脚本通过调试端口调用托盘菜单"退出"背后的同一个动作（index.ts 的 requestQuit）。
//   先起假网关：PYTHONUTF8=1 ../.venv/Scripts/python.exe tests/mock_gateway.py 8896
//   WXHOOK_CLIENT_PORT=8896 WXHOOK_CLIENT_NO_SPAWN=1 WXHOOK_CLIENT_USER_DATA=<一个独立目录> WXHOOK_CLIENT_DEBUG_HOOKS=1 \
//     node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion \
//     .verify-out/main/index.js --remote-debugging-port=9333 --remote-allow-origins=* --inspect=9229
//   WXHOOK_CLIENT_PORT=8896 WXHOOK_CLIENT_NO_SPAWN=1 WXHOOK_CLIENT_USER_DATA=<同一个独立目录> node tests/accept_tray.mjs
// 后面几个环境变量要和启动客户端时一致：第 2 步会照着它们再启动一个实例（撞上单实例锁，发完事件就退出）。
// 最后一个用例会让客户端退出。
import { spawn } from 'node:child_process'
import { connect, connectMain, dismissDialog, enterWhenReady, reporter, shown, until, windowIcons, windowState, windowsOf } from './cdp.mjs'

const page = await connect()
const report = reporter()
const click = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)}).click(), true`)
/** 页面卡住时 page.evaluate 会一直等：带上超时 */
const evaluateNow = (expression) => Promise.race([page.evaluate(expression), new Promise((_, reject) => setTimeout(() => reject(new Error('页面 5 秒内没有应答')), 5000))])
const nativeDialogVisible = async () => windowsOf(page).some((w) => w.class === '#32770' && w.visible)

/** 在脚本这边轮询（问的是操作系统和主进程，不是页面里的表达式，所以页面卡住时也能用） */
async function waitFor(probe, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs
  let last
  while (Date.now() < deadline) {
    last = await probe()
    if (last) return last
    await new Promise((done) => setTimeout(done, 200))
  }
  throw new Error(`等待超时（${timeoutMs}ms）：${label}；最后一次读到 ${JSON.stringify(last)}`)
}

/** 页面里的程序图标（BrandMark 画出来的 SVG）：大小、方砖的填充、是完整画法还是简笔画法 */
const iconFacts = (selector) =>
  page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    const svg = el?.querySelector('svg[data-icon="robot"]')
    if (!svg) return null
    const r = svg.getBoundingClientRect()
    return { w: Math.round(r.width), h: Math.round(r.height), fill: svg.querySelector('rect')?.getAttribute('fill') ?? null,
             antenna: Boolean(svg.querySelector('path')), rects: svg.querySelectorAll('rect').length, circles: svg.querySelectorAll('circle').length,
             bg: getComputedStyle(el).backgroundColor }
  })()`)

/** 界面里的退出确认框此刻的样子；没显示返回 null */
const confirmBox = () =>
  page.evaluate(`(() => {
    const el = document.querySelector('.el-message-box')
    if (!el || !el.offsetParent) return null
    const r = el.getBoundingClientRect()
    return { title: el.querySelector('.el-message-box__title')?.textContent.trim(), text: el.querySelector('.el-message-box__message')?.textContent.trim(),
             buttons: Array.from(el.querySelectorAll('.el-message-box__btns button')).map((b) => b.textContent.trim()),
             centered: Math.abs((r.left + r.right) / 2 - window.innerWidth / 2) < 2 && Math.abs((r.top + r.bottom) / 2 - window.innerHeight / 2) < 2 }
  })()`)
const confirmBoxShown = `Boolean(document.querySelector('.el-message-box')?.offsetParent)`
/** 等退出确认框出现，并等它的出现动画走完再读样子（动画中途位置还没到位） */
async function waitConfirmBox() {
  await until(page, confirmBoxShown, 5000, '出现退出确认框')
  await new Promise((done) => setTimeout(done, 500))
  return confirmBox()
}
/** 点退出确认框上文字为 label 的按钮，等确认框关掉 */
async function answerQuit(label) {
  await page.evaluate(`Array.from(document.querySelectorAll('.el-message-box__btns button')).find((b) => b.textContent.trim() === ${JSON.stringify(label)}).click(), true`)
  await until(page, `!${confirmBoxShown}`, 5000, `退出确认框关掉（点了"${label}"）`)
}

/** 收进托盘：点界面上的"关闭"，等到操作系统说窗口不可见 */
async function hideToTray(label) {
  await click('[data-testid="win-close"]')
  await waitFor(async () => (await windowState(page)).visible === false, 5000, `${label}：窗口收进托盘`)
  return windowState(page)
}

/** 等客户端彻底退出：调试连接断开，操作系统里也找不到这个进程 */
async function waitExited(label) {
  await Promise.race([page.closed, new Promise((_, reject) => setTimeout(() => reject(new Error(`15 秒内客户端还没有退出：${label}`)), 15000))])
  await waitFor(
    async () => {
      try {
        return !(await windowState(page))
      } catch {
        return true // 脚本找不到这个进程了
      }
    },
    10000,
    '进程结束'
  )
}

try {
  // ---- 1. 程序图标 ----
  await until(page, shown('.brand-logo'), 60000, '启动页出现')
  const startupIcon = await iconFacts('.brand-logo')
  report.check(
    '启动页左上角是程序图标：56×56，完整画法（方砖、天线、头、两只眼睛、嘴），方砖是渐变色',
    startupIcon?.w === 56 && startupIcon?.h === 56 && startupIcon.antenna && startupIcon.rects === 3 && startupIcon.circles === 3 && /^url\(#wxhook-tile-/.test(startupIcon.fill ?? ''),
    startupIcon
  )

  await enterWhenReady(page, 90000)

  const railIcon = await iconFacts('.rail-brand-mark')
  report.check(
    '侧边栏左上角是程序图标：22×22，简笔画法（方砖、头、两只眼睛，小尺寸下看得清），外面没有色块',
    railIcon?.w === 22 && railIcon?.h === 22 && !railIcon.antenna && railIcon.rects === 2 && railIcon.circles === 2 && /^url\(#wxhook-tile-/.test(railIcon.fill ?? '') && railIcon.bg === 'rgba(0, 0, 0, 0)',
    railIcon
  )

  const info = await page.evaluate(`window.wxhook.app.info()`)
  const closeTitle = await page.evaluate(`document.querySelector('[data-testid="win-close"]').title`)
  // Electron_NotifyIconHostWindow 是托盘图标在系统那边的宿主窗口：它在，说明图标已经登记到通知区域（图标本身默认收在溢出区里，自动化读不到）
  const trayHost = windowsOf(page).find((w) => w.class === 'Electron_NotifyIconHostWindow')
  report.check('托盘创建成功（主进程的报告 + 系统里托盘图标的宿主窗口都在），"关闭"按钮的提示说明了程序会继续运行', info.tray === true && Boolean(trayHost) && closeTitle.includes('托盘'), { tray: info.tray, trayHost: trayHost ?? null, closeTitle })

  // 窗口实际持有的图标：页面里读不到，问操作系统。期望 16px / 32px 两档简笔画法
  const icons = windowIcons(page)
  const scale = icons.dpi / 96
  const isWhite = ([r, g, b]) => r > 235 && g > 235 && b > 235
  const isTeal = ([r, g, b]) => r < 60 && g > 120 && g < 175 && Math.abs(g - b) < 20
  report.check(
    '窗口持有的图标是程序图标：小图标和大图标各一档，中间是机器人的白色头部、上部是青绿色方砖、四角透明',
    icons.small?.width === Math.round(16 * scale) && icons.big?.width === Math.round(32 * scale) &&
      icons.small.height === icons.small.width && icons.big.height === icons.big.width &&
      [icons.small, icons.big].every((icon) => isWhite(icon.center) && isTeal(icon.top) && icon.corner[3] === 0),
    icons
  )

  // ---- 2. 点"关闭"收进托盘；再启动一次把窗口找回来 ----
  const before = await page.evaluate(`location.hash`)
  await hideToTray('第一次')
  const visibility = await evaluateNow(`document.visibilityState`)
  report.check('点"关闭"：窗口收进托盘，程序没有退出（页面还连得上，停在原来的页面）', visibility === 'hidden' && (await evaluateNow(`location.hash`)) === before, { visibility })

  if (process.env.WXHOOK_CLIENT_USER_DATA && process.env.WXHOOK_CLIENT_NO_SPAWN === '1') {
    // 同一个数据目录 → 撞上单实例锁 → 它一退出，第一个实例就把窗口显示出来
    const entry = process.env.WXHOOK_CLIENT_ENTRY ?? '.verify-out/main/index.js'
    const second = spawn('node_modules/electron/dist/electron.exe', ['--disable-backgrounding-occluded-windows', '--disable-features=CalculateNativeWinOcclusion', entry], { stdio: 'ignore' })
    const secondCode = await new Promise((done, reject) => {
      second.on('exit', (code) => done(code))
      second.on('error', reject)
      setTimeout(() => reject(new Error('第二个实例 15 秒内没有退出（单实例锁没起作用？）')), 15000)
    })
    await waitFor(async () => (await windowState(page)).visible, 5000, '窗口重新显示')
    const shownVisibility = await evaluateNow(`document.visibilityState`)
    report.check(
      '再启动一次：新实例立刻退出，原窗口从托盘里回到屏幕上，页面还是原来那一页',
      secondCode === 0 && shownVisibility === 'visible' && (await evaluateNow(`location.hash`)) === before,
      { secondCode, shownVisibility }
    )
  } else {
    report.check('再启动一次（需要 WXHOOK_CLIENT_USER_DATA 和 WXHOOK_CLIENT_NO_SPAWN=1，见脚本开头）', false, { user: process.env.WXHOOK_CLIENT_USER_DATA ?? null, noSpawn: process.env.WXHOOK_CLIENT_NO_SPAWN ?? null })
  }

  // ---- 3. 托盘菜单"退出"→ 界面里的确认框 ----
  const main = await connectMain()
  await main.evaluate(`globalThis.__wxhook.requestQuit(), true`)
  const box = await waitConfirmBox()
  report.check(
    '托盘菜单选"退出"：界面里弹出退出确认框，居中，说明了退出的后果，按钮是 取消 / 退出',
    box?.title === '退出程序' && box.text.includes('连接器和网关会一并停止') && box.text.includes('不再执行') && box.buttons.join() === '取消,退出' && box.centered,
    box
  )
  await answerQuit('取消')
  report.check('点"取消"：确认框关掉，程序继续运行', (await evaluateNow(`1`)) === 1 && (await windowState(page)).visible)

  // 窗口收在托盘里时选"退出"：先把窗口显示出来，再弹确认框（不然确认框弹在一个看不见的窗口里）
  await hideToTray('第二次')
  await main.evaluate(`globalThis.__wxhook.requestQuit(), true`)
  await waitFor(async () => (await windowState(page)).visible, 5000, '窗口先显示出来')
  report.check('窗口收在托盘里时选"退出"：窗口先回到屏幕上，确认框弹在看得见的地方', (await evaluateNow(`document.visibilityState`)) === 'visible' && (await waitConfirmBox())?.title === '退出程序')
  await answerQuit('取消')

  // ---- 4. 界面来不及应答：改用系统的确认框 ----
  // 让页面的主线程忙 8 秒（死循环）：这段时间它收不到也答不了"请求退出"。
  // 不能用调试器的暂停来模拟——实测暂停只是不再跑定时器和微任务，主进程发来的消息照样被处理、照样应答
  const busyMs = 8000
  const busy = page.evaluate(`(() => { const end = Date.now() + ${busyMs}; while (Date.now() < end) {} return true })()`)
  await new Promise((done) => setTimeout(done, 600))
  await main.evaluate(`globalThis.__wxhook.requestQuit(), true`)
  const nativeDialog = await waitFor(() => windowsOf(page).find((w) => w.class === '#32770' && w.visible) ?? null, 8000, '系统的确认框出现')
  report.check('界面不回答时：改用系统的确认框，标题和界面的确认框一致', nativeDialog.title === '退出程序', nativeDialog)
  const dismissed = dismissDialog(page)
  await waitFor(async () => !(await nativeDialogVisible()), 5000, '系统的确认框关掉')
  report.check('系统的确认框点了"取消"：对话框关掉，程序还在', dismissed && windowsOf(page).some((w) => w.class === 'Chrome_WidgetWin_1' && w.title))
  // 页面缓过来后会收到那条迟到的"请求退出"：主进程已经用系统确认框处理过了，界面不该再弹一个
  await busy
  await new Promise((done) => setTimeout(done, 1500))
  report.check('页面缓过来后不再补弹界面的确认框，程序继续运行', (await evaluateNow(`1`)) === 1 && (await evaluateNow(confirmBoxShown)) === false)

  report.check('到这一步页面没有未捕获异常 / 控制台错误', page.problems.length === 0, page.problems)

  // ---- 确定退出 ----
  await main.evaluate(`globalThis.__wxhook.requestQuit(), true`)
  await waitConfirmBox()
  await page.evaluate(`Array.from(document.querySelectorAll('.el-message-box__btns button')).find((b) => b.textContent.trim() === '退出').click(), true`)
  await waitExited('点"退出"')
  report.check('点"退出"：客户端退出', true)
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
