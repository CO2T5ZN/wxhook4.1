// 场景三：真实环境。客户端自己启动网关（wxhook.server）和连接器（research/gateway.py，附加到正在运行的微信）。
// 只读检查：不发送任何真实消息，不改任何设置。
//
// 用法：先启动客户端（不带 WXHOOK_CLIENT_NO_SPAWN），再运行本脚本：
//   node node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion . --remote-debugging-port=9333 --remote-allow-origins=*
//   node tests/accept_real.mjs            # 正常启动
//   node tests/accept_real.mjs replace    # 8765 上先起一个旧版假网关（tests/mock_gateway.py 8765 --old），验证结束它并换成新服务
// 两个 Chromium 参数是为了窗口被挡住时页面照常渲染（弹窗的开合靠动画帧），原因见 accept_pages.mjs 开头。
import { connect, enterWhenReady, reporter, shown, until } from './cdp.mjs'

const scenario = process.argv[2] ?? 'plain'
const page = await connect()
const report = reporter()
const text = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)})?.textContent?.replace(/\\s+/g, ' ').trim() ?? null`)
const count = (selector) => page.evaluate(`document.querySelectorAll(${JSON.stringify(selector)}).length`)

try {
  if (scenario === 'replace') {
    await enterWhenReady(page, 180000)      // 替用户点"立即开始"；端口上是旧版服务，所以停在引导页
    await until(page, shown('[data-testid="guide-outdated"]'), 30000, '识别出端口上的旧版服务')
    report.check('端口上已有服务但不是当前版本：停在引导页', !(await page.evaluate(`location.hash.startsWith('#/main')`)), await text('[data-testid="guide-outdated"]'))
    await page.evaluate(`document.querySelector('[data-testid="replace-server"]').click(), true`)
    await until(page, "Boolean(document.querySelector('.el-message-box'))", 5000, '出现确认框')
    await page.evaluate(`document.querySelector('.el-message-box .el-message-box__btns .el-button--primary').click(), true`)
    report.check('确认后开始处理', true)
  }

  // 环境检测通过后应用停在"立即开始"：enterWhenReady 替用户点一下，再等到启动两个进程、进入主界面
  await enterWhenReady(page, 180000)
  report.check('环境检测通过，点"立即开始"后进入主界面', true)
  // 脚本可能接在一个已经打开的客户端后面跑（上一次停在别的页面）：先回到消息页
  await page.evaluate(`document.querySelector('[data-testid="nav-messages"]').click(), true`)
  await until(page, `location.hash === '#/main/messages'`, 5000, '回到消息页')

  // ---- 两个进程确实是客户端启动的、并且都活着 ----
  const snapshot = await page.evaluate(`window.wxhook.procs.snapshot()`)
  const status = await page.evaluate(`fetch('http://127.0.0.1:8765/api/status').then((r) => r.json())`)
  report.check('网关由客户端启动并运行在 8765', snapshot.server.state === 'running' && snapshot.server.owned === true, snapshot.server)
  report.check(
    '连接器由客户端启动并附加到微信主进程',
    snapshot.connector.state === 'running' && snapshot.connector.owned === true && status.weixin_pid !== null && snapshot.connector.pid === status.weixin_pid,
    { connector: snapshot.connector, weixin_pid: status.weixin_pid }
  )
  report.check('网关状态：密钥仍可解密、自动化引擎在运行', Array.isArray(status.db_keys_verified) && status.db_keys_verified[0] > 0 && status.automation === true, { keys: status.db_keys_verified, automation: status.automation })

  // ---- 状态栏 ----
  const weixin = await text('[data-testid="st-weixin"]')
  const connector = await text('[data-testid="st-connector"]')
  const server = await text('[data-testid="st-server"]')
  const keys = await text('[data-testid="st-keys"]')
  report.check('状态栏：微信版本 + 已连接', weixin === '4.1.12.55 · 已连接', weixin)
  report.check('状态栏：连接器运行中并带微信 PID', connector === `连接器 运行中 · PID ${status.weixin_pid}`, connector)
  report.check('状态栏：网关地址', server === '网关 127.0.0.1:8765', server)
  report.check('状态栏：解密密钥 已解出/总数', /^解密密钥 \d+\/\d+$/.test(keys ?? ''), keys)
  report.check('没有掉线 / 密钥未获取提示条', (await count('.banner')) === 0, await page.evaluate(`Array.from(document.querySelectorAll('.banner')).map((el) => el.textContent.trim())`))

  // ---- 四个页面都能读到真实数据 ----
  await until(page, shown('[data-testid="msg-table"]'), 10000, '消息页')
  const msgRows = await count('[data-testid="msg-table"] tbody tr.msg-row')
  const empty = await text('[data-testid="msg-table"] td.empty')
  report.check('消息页：有数据就列出来，没有就说明从现在开始记录', msgRows > 0 || /还没有收到消息/.test(empty ?? ''), { rows: msgRows, empty })
  const sample = await page.evaluate(`Array.from(document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row')).slice(0, 5).map((tr) => Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.replace(/\\s+/g, ' ').trim().slice(0, 24)))`)
  console.log('   最近几条（每格截到 24 字）：', JSON.stringify(sample))

  await page.evaluate(`document.querySelector('[data-testid="nav-autoreply"]').click(), true`)
  await until(page, `${shown('[data-testid="card-ai"]')} && !document.querySelector('[data-testid="autoreply-error"]') && document.querySelector('[data-testid="switch-master"]') !== null`, 15000, '自动回复页')
  const autoreply = await page.evaluate(`({ master: document.querySelector('[data-testid="switch-master"]').classList.contains('is-checked'), scope: Array.from(document.querySelectorAll('.scope-list .radio')).find((el) => el.querySelector('input').checked)?.dataset.testid, prompt: document.querySelector('#ai-prompt').value.slice(0, 12) })`)
  report.check('自动回复页：读到保存的设置和内置提示词', autoreply.scope === 'scope-all' && /聊天助手/.test(autoreply.prompt), autoreply)

  await page.evaluate(`document.querySelector('[data-testid="nav-schedule"]').click(), true`)
  await until(page, `${shown('[data-testid="task-table"]')} && !document.querySelector('[data-testid="task-error"]') && (document.querySelector('[data-testid="task-table"] td.empty') !== null || document.querySelector('[data-testid="task-table"] tr[data-task]') !== null)`, 15000, '定时消息页')
  report.check('定时消息页：读到任务列表', true)

  await page.evaluate(`document.querySelector('[data-testid="nav-settings"]').click(), true`)
  await until(page, `${shown('[data-testid="card-notify"]')} && !document.querySelector('[data-testid="settings-error"]') && document.querySelector('[data-testid="switch-auto-download"]') !== null`, 15000, '软件设置页')
  const settings = await page.evaluate(`({ autoDownload: document.querySelector('[data-testid="switch-auto-download"]').classList.contains('is-checked'), notify: document.querySelector('[data-testid="switch-notify"]').classList.contains('is-checked'), about: document.querySelector('[data-testid="about"]').textContent.replace(/\\s+/g, ' ').trim() })`)
  report.check('软件设置页：读到两个开关和关于信息', settings.about === '客户端 0.1.0 · 适配微信 4.1.12.55 · 网关 127.0.0.1:8765', settings)

  report.check('页面没有未捕获异常 / 控制台错误 / 内容安全策略拦截', page.problems.length === 0, page.problems)
  report.check('没有失败的请求', page.httpErrors.length === 0, page.httpErrors)
} catch (e) {
  report.check('脚本执行中断：' + (e instanceof Error ? e.message : String(e)), false, e instanceof Error ? e.stack.split('\n').slice(0, 3) : e)
} finally {
  page.close()
}
process.exit(report.summary() ? 0 : 1)
