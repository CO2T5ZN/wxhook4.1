// 场景五的补充：托盘图标文件读不到时，关闭窗口应当等于退出（没有托盘可收）。
// 用法：先把 client/build/ 改名（模拟图标文件缺失），按 accept_pages.mjs 的方式起客户端，再运行本脚本，最后把目录改回来。
//   WXHOOK_CLIENT_PORT=8896 node tests/accept_tray_missing.mjs
// 最后一个用例会让客户端退出。
import { connect, enterWhenReady, reporter, shown, until, windowState } from './cdp.mjs'

const page = await connect()
const report = reporter()
const click = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)}).click(), true`)

try {
  await until(page, shown('.brand-logo'), 60000, '启动页出现')
  // 界面里的图标是 SVG 现画的，不依赖 build/ 下的位图文件
  const startupIcon = await page.evaluate(`(() => { const svg = document.querySelector('.brand-logo svg[data-icon="robot"]'); return svg ? Math.round(svg.getBoundingClientRect().width) : null })()`)
  report.check('位图文件缺失时界面里的图标照常显示', startupIcon === 56, startupIcon)

  await enterWhenReady(page, 90000)
  const info = await page.evaluate(`window.wxhook.app.info()`)
  const closeTitle = await page.evaluate(`document.querySelector('[data-testid="win-close"]').title`)
  report.check('托盘没有创建，"关闭"按钮的提示不再提托盘', info.tray === false && closeTitle === '关闭', { tray: info.tray, closeTitle })

  await click('[data-testid="win-close"]')
  await Promise.race([page.closed, new Promise((_, reject) => setTimeout(() => reject(new Error('10 秒内客户端还没有退出')), 10000))])
  report.check('点"关闭"：没有托盘可收，客户端直接退出', true)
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
