// 场景五：弹窗的位置与内部滚动、全局滚动条的样式。
//
// 弹窗逐个打开量一遍：是不是在窗口里垂直、水平都居中；内容超高时是不是只在弹窗内部滚动、标题和底部按钮不动。
// 先在正常窗口下量，再把窗口缩到最小尺寸（980×640）量一遍，结束时恢复原大小。
// 滚动条：量占位宽度；用截图取像素，对比"鼠标不在 / 在可滚动区域上"时滑块位置的颜色。
//
// 用法：按 cdp.mjs 开头的方式起客户端（WXHOOK_CLIENT_PORT 指向假网关），再运行：
//   WXHOOK_CLIENT_PORT=8876 node tests/accept_dialogs.mjs [截图前缀]
// 给了截图前缀（例如 tests/temp_dialog）就把几张图存下来给人看。
import { execFileSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { connect, enterWhenReady, moveMouse, pixelAt, reporter, screenshot, shown, until } from './cdp.mjs'

const DEBUG_PORT = Number(process.env.WXHOOK_DEBUG_PORT) || 9333
const WINSTATE_PS1 = fileURLToPath(new URL('./winstate.ps1', import.meta.url))
const SHOTS = process.argv[2] ?? ''
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

const page = await connect()
const report = reporter()
const click = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)}).click(), true`)
const dialogButton = (dialog, label) =>
  page.evaluate(
    `(() => { const b = Array.from(document.querySelectorAll(${JSON.stringify(dialog + ' .el-dialog__footer button')})).find((el) => el.textContent.trim() === ${JSON.stringify(label)}); if (!b) return false; b.click(); return true })()`
  )
/** 问操作系统：验证实例的窗口状态；带 -Width / -Height 时顺便改窗口大小 */
const winstate = (args = []) =>
  JSON.parse(
    execFileSync('pwsh', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', WINSTATE_PS1, '-Port', String(DEBUG_PORT), ...args], {
      encoding: 'utf8'
    }).trim() || 'null'
  )

const PICKER = '[data-testid="dlg-picker"]'
const KEYWORD = '[data-testid="dlg-keyword"]'
const TASK = '[data-testid="dlg-task"]'
const RECORD = '[data-testid="dlg-record"]'

/** 量一个弹窗：位置、居中程度、内容区和列表的滚动情况 */
const measure = (selector, listSelector = null) =>
  page.evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    if (!el) return null
    const box = (n) => { if (!n) return null; const b = n.getBoundingClientRect(); return { top: Math.round(b.top), bottom: Math.round(b.bottom) } }
    const r = el.getBoundingClientRect()
    const body = el.querySelector('.el-dialog__body')
    const list = ${JSON.stringify(listSelector)} ? el.querySelector(${JSON.stringify(listSelector)}) : null
    const overlay = el.closest('.el-overlay-dialog')
    return {
      top: Math.round(r.top), bottom: Math.round(r.bottom), height: Math.round(r.height), width: Math.round(r.width),
      innerHeight: window.innerHeight, innerWidth: window.innerWidth,
      centerY: Math.round(r.top + r.height / 2 - window.innerHeight / 2),
      offsetX: Math.round(r.left - (window.innerWidth - r.width) / 2),
      header: box(el.querySelector('.el-dialog__header')), footer: box(el.querySelector('.el-dialog__footer')),
      body: body ? { scrollHeight: body.scrollHeight, clientHeight: body.clientHeight, overflowY: getComputedStyle(body).overflowY } : null,
      list: list ? { scrollHeight: list.scrollHeight, clientHeight: list.clientHeight } : null,
      overlayScrolls: Boolean(overlay && overlay.scrollHeight > overlay.clientHeight + 1)
    }
  })()`)

/** 量确认框（ElMessageBox）：只要位置 */
const measureBox = () =>
  page.evaluate(`(() => {
    const el = document.querySelector('.el-message-box')
    if (!el) return null
    const r = el.getBoundingClientRect()
    return { height: Math.round(r.height), innerHeight: window.innerHeight, centerY: Math.round(r.top + r.height / 2 - window.innerHeight / 2), top: Math.round(r.top), bottom: Math.round(r.bottom) }
  })()`)

function checkDialog(label, m, { scrollExpected = null } = {}) {
  if (!m) {
    report.check(`${label}：打开了`, false, '没有找到弹窗')
    return
  }
  report.check(
    `${label}：在窗口里垂直、水平都居中`,
    Math.abs(m.centerY) <= 2 && Math.abs(m.offsetX) <= 2,
    { 上边距: m.top, 下边距: m.innerHeight - m.bottom, 垂直中心偏移: m.centerY, 水平中心偏移: m.offsetX, 弹窗高: m.height, 窗口高: m.innerHeight }
  )
  report.check(
    `${label}：整个弹窗在窗口内（上下至少留 16px），弹窗外面没有滚动条`,
    m.top >= 16 && m.bottom <= m.innerHeight - 16 && !m.overlayScrolls,
    { top: m.top, bottom: m.bottom, 窗口高: m.innerHeight, 外层遮罩可滚动: m.overlayScrolls }
  )
  const scrolls = m.body.scrollHeight > m.body.clientHeight + 1
  if (scrolls) {
    report.check(
      `${label}：内容超高时在弹窗内部滚动，标题和底部按钮留在原位`,
      m.body.overflowY === 'auto' && m.header?.top === m.top && m.footer?.bottom === m.bottom,
      { 内容区: m.body, 标题: m.header, 底部: m.footer, 弹窗: { top: m.top, bottom: m.bottom } }
    )
  }
  if (scrollExpected === true) report.check(`${label}：这个尺寸下内容超高，出现了内部滚动`, scrolls, m.body)
  if (m.list) report.check(`${label}：列表高度不超过 400px（更高的内容在自己内部滚动）`, m.list.clientHeight <= 400, m.list)
}

async function afterOpen(selector) {
  await until(page, shown(selector), 8000, `打开 ${selector}`)
  await sleep(450)                                  // 等开合动画走完再量
}

async function closeDialog(selector, label) {
  await dialogButton(selector, label)
  await until(page, `!(${shown(selector)})`, 5000, `关闭 ${selector}`)
}

/** 截一张弹窗的图（给人看） */
async function shot(selector, name) {
  if (!SHOTS) return
  const rect = await page.evaluate(`(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return { x: Math.max(0, Math.round(r.left)), y: Math.max(0, Math.round(r.top)), width: Math.min(Math.round(r.width), window.innerWidth), height: Math.min(Math.round(r.height), window.innerHeight) } })()`)
  await screenshot(page, `${SHOTS}_${name}.png`, rect)
}

/** 逐个打开弹窗量一遍，量完关掉。taskScrolls：这个窗口尺寸下"新建定时消息"的内容应该超高 */
async function sweep(stage, { taskScrolls = false } = {}) {
  await click('[data-testid="nav-autoreply"]')
  await until(page, `location.hash === '#/main/autoreply' && ${shown('[data-testid="card-ai"]')}`, 10000, '自动回复页')

  await click('[data-testid="pick-blacklist"]')
  await afterOpen(PICKER)
  checkDialog(`${stage} 选择联系人`, await measure(PICKER, '.picker-list'))
  await shot(PICKER, `${stage}_picker`)
  await closeDialog(PICKER, '取消')

  await click('[data-testid="add-keyword"]')
  await afterOpen(KEYWORD)
  checkDialog(`${stage} 添加关键词`, await measure(KEYWORD))
  await closeDialog(KEYWORD, '取消')

  await click('[data-testid="nav-schedule"]')
  await until(page, `location.hash === '#/main/schedule' && document.querySelectorAll('[data-testid="task-table"] tbody tr[data-task]').length > 0`, 10000, '定时消息页')

  await click('[data-testid="new-task"]')
  await afterOpen(TASK)
  checkDialog(`${stage} 新建定时消息`, await measure(TASK), { scrollExpected: taskScrolls ? true : null })
  await shot(TASK, `${stage}_task`)
  if (taskScrolls) await checkPinnedAfterScroll(TASK, `${stage} 新建定时消息`)
  await click('[data-testid="nt-pick-contact"]')
  await afterOpen(PICKER)
  checkDialog(`${stage} 新建定时消息里的选择联系人`, await measure(PICKER, '.picker-list'))
  await shot(PICKER, `${stage}_picker_in_task`)
  await closeDialog(PICKER, '取消')
  await closeDialog(TASK, '取消')

  await click('[data-testid="num-all-3"]')
  await afterOpen(RECORD)
  checkDialog(`${stage} 发送记录`, await measure(RECORD, '.rec-list'))
  await shot(RECORD, `${stage}_record`)
  await closeDialog(RECORD, '关闭')

  // 挑一个还能取消的任务来量确认框。不能写死 1 号：accept_pages 跑过之后它已经是"已取消"
  const cancelId = await page.evaluate(`document.querySelector('[data-testid^="task-cancel-"]')?.dataset.testid ?? null`)
  if (!cancelId) throw new Error('定时消息页没有可以取消的任务（假网关里的待执行任务都被取消了？重启假网关）')
  await click(`[data-testid="${cancelId}"]`)
  await until(page, `Boolean(document.querySelector('.el-message-box'))`, 5000, '出现确认框')
  await sleep(400)
  const box = await measureBox()
  report.check(`${stage} 确认框：在窗口里垂直居中、在窗口内`, box && Math.abs(box.centerY) <= 2 && box.top >= 0 && box.bottom <= box.innerHeight, box)
  await page.evaluate(`(() => { const b = Array.from(document.querySelectorAll('.el-message-box__btns button')).find((el) => el.textContent.trim() === '返回'); if (b) b.click(); return Boolean(b) })()`)
  await until(page, `!document.querySelector('.el-message-box')`, 5000, '关闭确认框')
}

/** 内容滚到底之后标题和底部按钮还在原位 */
async function checkPinnedAfterScroll(selector, label) {
  const before = await measure(selector)
  if (!(before.body.scrollHeight > before.body.clientHeight + 1)) return
  await page.evaluate(`(() => { const body = document.querySelector(${JSON.stringify(selector + ' .el-dialog__body')}); body.scrollTop = body.scrollHeight; return body.scrollTop })()`)
  await sleep(150)
  const after = await measure(selector)
  report.check(
    `${label}：内容滚到底后标题和底部按钮还在原位`,
    after.header?.top === before.header?.top && after.footer?.bottom === before.footer?.bottom && after.top === before.top && after.height === before.height,
    { 前: { top: before.top, height: before.height, 标题: before.header, 底部: before.footer }, 后: { top: after.top, height: after.height, 标题: after.header, 底部: after.footer } }
  )
}

/** 滚动条：占位宽度 + 像素对比（鼠标不在 / 在可滚动区域上 / 再移开） */
const lum = ([r, g, b]) => 0.2126 * r + 0.7152 * g + 0.0722 * b
/** 滚动条中线上一串取样点亮度的最小值。不盯着固定的一点：假网关每 5 秒推一条消息，表格一重排滑块就挪位置 */
async function darkestOnTrack(x, top, bottom) {
  let darkest = Infinity
  for (let y = top + 6; y < bottom - 6; y += 8) darkest = Math.min(darkest, lum(await pixelAt(page, x, y)))
  return darkest
}
/** 再叠加时间维度：一段时间里反复取样取最暗，容忍取样间隙里表格重排 */
async function darkestOverTime(x, top, bottom, tries = 6) {
  let darkest = Infinity
  for (let i = 0; i < tries; i++) {
    darkest = Math.min(darkest, await darkestOnTrack(x, top, bottom))
    await sleep(150)
  }
  return darkest
}
async function checkScrollbar() {
  await click('[data-testid="nav-messages"]')
  await until(page, `document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row').length > 0`, 10000, '消息页有数据')
  const sb = await page.evaluate(`(() => {
    const el = document.querySelector('[data-testid="msg-table"]')
    el.scrollTop = 0
    const r = el.getBoundingClientRect()
    return { thickness: el.offsetWidth - el.clientWidth, scrolls: el.scrollHeight > el.clientHeight, left: r.left, top: Math.round(r.top), bottom: Math.round(r.bottom), right: Math.round(r.right) }
  })()`)
  report.check('消息表格可以滚动（有纵向溢出）', sb.scrolls, sb)
  report.check('滚动条占位宽度是 8px（Windows 默认 17px）', sb.thickness === 8, { 占位宽度: sb.thickness })
  const x = Math.round(sb.right - sb.thickness / 2)       // 滚动条中线
  await moveMouse(page, 4, 300)                             // 先移开（左侧导航栏不是可滚动区域）
  await sleep(250)
  const rest = await darkestOverTime(x, sb.top, sb.bottom)
  await moveMouse(page, Math.round(sb.left + 300), sb.top + 60)   // 移到表格内容上
  await sleep(250)
  const hover = await darkestOverTime(x, sb.top, sb.bottom)
  if (SHOTS) await screenshot(page, `${SHOTS}_scrollbar_hover.png`, { x: sb.right - 40, y: sb.top, width: 40, height: 200, scale: 5 })
  await moveMouse(page, 4, 300)
  await sleep(250)
  const restAgain = await darkestOverTime(x, sb.top, sb.bottom)
  if (SHOTS) await screenshot(page, `${SHOTS}_scrollbar_rest.png`, { x: sb.right - 40, y: sb.top, width: 40, height: 200, scale: 5 })
  report.check('鼠标不在时滑块位置是透明的（和背景一个颜色）', Math.abs(rest - restAgain) <= 2 && rest > 200, { 鼠标不在: rest, 再移开: restAgain })
  report.check('鼠标移到可滚动区域上时滑块显示出来（浅灰色）', hover < rest - 20 && hover > 120, { 鼠标不在: rest, 悬停: hover })
}

const original = winstate()
try {
  await enterWhenReady(page, 120000)
  await checkScrollbar()
  await sweep('正常窗口')

  winstate(['-Width', '980', '-Height', '640'])                       // 客户端允许的最小尺寸
  await until(page, `window.innerHeight <= 641`, 8000, '窗口缩到 640 高')
  await sleep(400)
  await sweep('最小窗口', { taskScrolls: true })
} catch (e) {
  report.check('脚本执行中断：' + (e instanceof Error ? e.message : String(e)), false, e instanceof Error ? e.stack.split('\n').slice(0, 3) : e)
} finally {
  try {
    winstate(['-Width', String(original.width), '-Height', String(original.height)])   // 恢复原大小
  } catch {
    // 客户端已经不在了
  }
  page.close()
}
process.exit(report.summary() ? 0 : 1)
