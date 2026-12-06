// 关闭调试端口上的客户端：请主进程退出（走正常的退出流程：只结束它自己启动的进程）。
// 点界面上的"关闭"只是收进托盘，关不掉；调试协议的 Browser.close 也是同一条"关闭窗口"的路径。
//   node tests/close_client.mjs
import { connect } from './cdp.mjs'

const page = await connect()
await page.evaluate(`window.wxhook.app.quit().catch(() => true), true`)
console.log('已请求客户端退出')
process.exit(0)
