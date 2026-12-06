// 场景二：四个页面与弹窗，对着假网关（tests/mock_gateway.py）做 DOM 断言。
//
// 用法：先起假网关和客户端，再运行本脚本：
//   python client/tests/mock_gateway.py 8876
//   WXHOOK_CLIENT_PORT=8876 WXHOOK_CLIENT_NO_SPAWN=1 node_modules/electron/dist/electron.exe --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion . --remote-debugging-port=9333 --remote-allow-origins=*
//   node tests/accept_pages.mjs            # 全部页面
//   node tests/accept_pages.mjs outdated   # 端口上是旧版服务时的引导（假网关加 --old 启动）
//   node tests/accept_pages.mjs pages schedule settings   # 只跑指定的页面
// 那两个 Chromium 参数不能省：窗口被别的窗口完全挡住时页面会暂停动画帧，弹窗会卡在关闭动画的中途，脚本就挂住了。
import { change, check, connect, enterWhenReady, reporter, shown, typeInto, until } from './cdp.mjs'

const scenario = process.argv[2] ?? 'pages'
const page = await connect()
const report = reporter()
const click = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)}).click(), true`)
const text = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)})?.textContent?.replace(/\\s+/g, ' ').trim() ?? null`)
const count = (selector) => page.evaluate(`document.querySelectorAll(${JSON.stringify(selector)}).length`)
/** 表格里某一行的第 n 个单元格文字（从 1 数） */
const cell = (rowSelector, index) =>
  page.evaluate(`(() => {
    const row = document.querySelector(${JSON.stringify(rowSelector)})
    if (!row) return null
    const td = row.querySelectorAll('td')[${index}]
    return td ? td.textContent.replace(/\\s+/g, ' ').trim() : null
  })()`)
/** 确认 Element Plus 的确认框（点主按钮） */
const confirmBox = async () => {
  await until(page, "Boolean(document.querySelector('.el-message-box .el-message-box__btns .el-button--primary'))", 5000, '出现确认框')
  await click('.el-message-box .el-message-box__btns .el-button--primary')
}
/** 脚本故意触发的失败请求（"方法 路径 状态"）；结尾和页面实际收到的失败响应比对 */
const expectedHttp = new Set()
const expectHttp = (method, path, status) => expectedHttp.add(`${method} ${path} ${status}`)
/** 允许出现、但不要求一定出现的失败请求（例如页面加载时就发生、可能早于调试协议连上的） */
const toleratedHttp = new Set()

const switchOn = (selector) => page.evaluate(`document.querySelector(${JSON.stringify(selector)})?.classList.contains('is-checked') ?? null`)
/** 点某个弹窗底部文字为 label 的按钮（取消 / 关闭） */
const dialogButton = (dialog, label) =>
  page.evaluate(
    `(() => { const b = Array.from(document.querySelectorAll(${JSON.stringify(dialog + ' .el-dialog__footer button')})).find((el) => el.textContent.trim() === ${JSON.stringify(label)}); if (!b) return false; b.click(); return true })()`
  )

const SECTIONS = { messages: sectionMessages, autoreply: sectionAutoreply, schedule: sectionSchedule, settings: sectionSettings }

/** 今天的日期（假网关的定时任务是相对"今天"生成的，界面按本地时间显示） */
const pad2 = (n) => String(n).padStart(2, '0')
const TODAY = `${new Date().getFullYear()}-${pad2(new Date().getMonth() + 1)}-${pad2(new Date().getDate())}`
/** 假网关的地址：和客户端连的那个一致（环境变量 WXHOOK_CLIENT_PORT，默认 8876）。同时有别人在验证时各用各的端口 */
const GATEWAY = `127.0.0.1:${process.env.WXHOOK_CLIENT_PORT || '8876'}`

try {
  // 环境检测通过后应用停在"立即开始"：enterWhenReady 替用户点一下，等到进入主界面或出现引导
  await enterWhenReady(page, 90000)
  if (scenario === 'outdated') {
    // ---- 端口上是旧版本的网关：不进主界面，说明原因并给出处理按钮 ----
    await until(page, shown('[data-testid="guide-outdated"]'), 30000, '出现"网关需要更新"引导')
    const guide = await text('[data-testid="guide-outdated"]')
    report.check('不进主界面，停在启动页', !(await page.evaluate(`location.hash.startsWith('#/main')`)), await page.evaluate('location.hash'))
    report.check('引导里说明了是旧版本的网关服务、缺哪些接口', /旧版本的网关服务/.test(guide) && /缺少接口/.test(guide) && guide.includes('/api/messages/recent'), guide)
    report.check('说明不影响微信和连接器', guide.includes('不影响微信和连接器'), guide)
    report.check('有"结束旧服务并由客户端启动"按钮和"重新检测"', (await count('[data-testid="replace-server"]')) === 1 && guide.includes('重新检测'), guide)
    const pill = await text('[data-testid="proc-pill-server"]')
    report.check('服务进程卡片里网关标成启动失败', /启动失败/.test(pill ?? ''), pill)
    await click('[data-testid="replace-server"]')
    await until(page, "Boolean(document.querySelector('.el-message-box'))", 5000, '出现确认框')
    const box = await text('.el-message-box')
    report.check('结束进程前先确认，说明只结束网关', box.includes('结束旧服务') && box.includes('不影响微信和连接器'), box)
    await confirmBox()
    // 确认后启动流程会重新走一遍（引导先消失再出现）；等确认框关完、流程重新停下再读
    await until(page, `!document.querySelector('.el-message-box')`, 5000, '确认框关闭')
    await until(page, `document.querySelector('[data-testid="startup"]')?.dataset.phase === 'failed' && ${shown('[data-testid="guide-outdated"]')}`, 15000, '只检测模式下仍是旧版引导')
    await new Promise((resolve) => setTimeout(resolve, 600))
    report.check('只检测模式（不结束进程）下处理后仍是旧版引导，没有误杀', (await count('[data-testid="guide-outdated"]')) === 1 && (await page.evaluate(`document.querySelector('[data-testid="startup"]')?.dataset.phase`)) === 'failed', await text('[data-testid="guide-outdated"]'))
  } else {
    await runPages()
  }

  report.check('页面没有未捕获异常 / 控制台错误 / 内容安全策略拦截', page.problems.length === 0, page.problems)
  const seen = new Set(page.httpErrors.map((item) => `${item.method} ${item.path} ${item.status}`))
  const unexpected = page.httpErrors.filter((item) => !expectedHttp.has(`${item.method} ${item.path} ${item.status}`) && !toleratedHttp.has(`${item.method} ${item.path} ${item.status}`))
  report.check('没有意外的失败请求（脚本故意触发的除外，且都如期发生）', unexpected.length === 0 && [...expectedHttp].every((key) => seen.has(key)), { unexpected, 没发生的预期失败: [...expectedHttp].filter((key) => !seen.has(key)) })
} catch (e) {
  report.check('脚本执行中断：' + (e && e.message ? e.message : String(e)), false, e instanceof Error ? e.stack.split('\n').slice(0, 3) : e)
} finally {
  page.close()
}
process.exit(report.summary() ? 0 : 1)

/** 各个页面。命令行里给了页面名就只跑这几页（例如：node tests/accept_pages.mjs pages schedule settings）。 */
async function runPages() {
  await until(page, `location.hash.startsWith('#/main')`, 30000, '进入主界面')
  const wanted = process.argv.slice(3).filter((name) => name in SECTIONS)
  for (const name of wanted.length ? wanted : Object.keys(SECTIONS)) {
    await click(`[data-testid="nav-${name}"]`)
    await until(page, `location.hash === '#/main/${name}'`, 10000, `切换到 ${name}`)
    await SECTIONS[name]()
  }
}

async function sectionMessages() {

  // ================= 消息面板 =================
  await until(page, `document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row').length >= 17`, 20000, '最近消息出现')
  toleratedHttp.add('GET /api/image 404')   // 那张故意"未下载"的图片：缩略图加载一次、问原因一次
  await until(page, `Array.from(document.querySelectorAll('[data-testid="thumb"]')).every((img) => img.complete)`, 20000, '缩略图加载完')

    report.check('固定显示最近 50 条', (await count('[data-testid="msg-table"] tbody tr.msg-row')) === 50 && (await text('[data-testid="msg-count"]')) === '显示最近 50 条', await text('[data-testid="msg-count"]'))
    // 假网关每隔 5 秒推一条"实时推送"消息到最上面，时机不定：取第一条不是推送的消息来核对各列
    const first = await page.evaluate(`(() => { const tr = Array.from(document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row')).find((row) => !/实时推送/.test(row.textContent)); return tr ? Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.replace(/\\s+/g, ' ').trim()) : null })()`)
    report.check(
      '消息行：时间、群聊、会话名、发送人、类型、原文',
      first[0] === '14:32:08' && first[1] === '群聊产品交流群' && first[2] === '张伟' && first[3] === '文本' && first[4] === '今晚八点开会，@李娜 记得把方案带上',
      first
    )
    report.check('语音只显示"语音"', (await cell('[data-kind="voice"]', 4)) === '语音', await cell('[data-kind="voice"]', 4))
    report.check('文件只显示文件名', (await cell('[data-kind="file"]', 4)) === '需求规格说明书_v3.2.pdf', await cell('[data-kind="file"]', 4))
    const link = await cell('[data-kind="link"]', 4)
    report.check('链接：摘要 + 补充说明', link === 'Flutter 3.44 正式发布新增桌面端窗口管理与渲染优化', link)
    const quote = await cell('[data-kind="quote"]', 4)
    report.check('引用：回复摘要 + 被引用内容', quote === '回复 王芳：收到，明天给方案什么时候能好？', quote)
    const mini = await cell('[data-kind="miniprogram"]', 4)
    report.check('小程序：摘要 + 补充说明', mini === '腾讯文档 · 项目排期表点击查看小程序', mini)
    report.check('系统消息：摘要', (await cell('[data-kind="system"]', 4)) === '"李娜"邀请"周杰"加入了群聊', await cell('[data-kind="system"]', 4))
    const unsupported = await page.evaluate(`Array.from(document.querySelectorAll('[data-kind="sticker"] [data-testid="unsupported"], [data-kind="video"] [data-testid="unsupported"], [data-kind="location"] [data-testid="unsupported"]')).map((el) => el.textContent.trim())`)
    report.check('表情、视频、位置没有摘要：显示"不支持该内容"', unsupported.length === 3 && unsupported.every((t) => t === '不支持该内容'), unsupported)
    report.check('本机发出的消息带"本机发出"标记', (await count('.self-tag')) === 1)
    const placeholder = await cell('tr.msg-row[data-kind="image"]:not(:has([data-testid="thumb"])):not(:has([data-testid="thumb-missing"]))', 4)
    report.check('本机刚发出的图片（没有服务器 ID）显示占位说明', placeholder === '图片（刚发出，暂不能显示）', placeholder)

    // 缩略图：保持长宽比，宽不超过 160、高不超过 120
    const thumbs = await page.evaluate(`Array.from(document.querySelectorAll('[data-testid="thumb"]')).map((img) => ({ w: img.clientWidth, h: img.clientHeight, nw: img.naturalWidth, nh: img.naturalHeight }))`)
    const fits = thumbs.every((t) => t.nw > 0 && t.w <= 160 && t.h <= 120 && (t.w === 160 || t.h === 120) && Math.abs(t.nw / t.nh - t.w / t.h) < 0.02)
    report.check('缩略图保持长宽比，最大 160×120（横图 / 竖图 / 宽图各一张）', thumbs.length === 3 && fits, thumbs)

    const missing = await text('[data-testid="thumb-missing"]')
    const missingTitle = await page.evaluate(`document.querySelector('[data-testid="thumb-missing"]')?.getAttribute('title') ?? ''`)
    report.check(
      '未下载的图片显示"图片未下载"和下载按钮，原因放在悬停提示里',
      (await count('[data-testid="thumb-missing"]')) === 1 && /^图片未下载\s*下载$/.test(missing ?? '') && (await count('[data-testid="dl-img"]')) === 1 && /还没有下载/.test(missingTitle),
      { missing, missingTitle }
    )
    await click('[data-testid="dl-img"]')
    await until(page, `document.querySelectorAll('[data-testid="thumb"]').length === 4 && Array.from(document.querySelectorAll('[data-testid="thumb"]')).every((img) => img.complete)`, 30000, '手动下载后缩略图出现')
    const downloaded = await page.evaluate(`(() => { const img = document.querySelector('[data-testid="msg-table"] img[src*="svrid=7004"]'); return img ? { w: img.clientWidth, h: img.clientHeight, nw: img.naturalWidth, nh: img.naturalHeight } : null })()`)
    report.check('点"下载"后缩略图显示出来（1280×720 → 160×90）', (await count('[data-testid="thumb-missing"]')) === 0 && downloaded?.w === 160 && downloaded?.h === 90, downloaded)

    // 假网关每隔 5 秒推一条私聊消息，所以和它此刻的数量比，而不是写死
    const sameAsGateway = (source) =>
      `(async () => { const live = (await (await fetch('http://${GATEWAY}/api/messages/recent?limit=50&source=${source}')).json()).count; const rows = document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row').length; return rows > 20 && rows === live })()`
    const only = (source) => page.evaluate(`Array.from(document.querySelectorAll('[data-testid="msg-table"] tbody tr.msg-row .src-badge')).every((el) => el.classList.contains('${source}'))`)
    await click('[data-testid="msg-source-group"]')
    await until(page, sameAsGateway('group'), 10000, '筛选群聊')
    report.check('来源筛选：只列群聊，条数和网关一致', await only('group'), await text('[data-testid="msg-count"]'))
    await click('[data-testid="msg-source-private"]')
    await until(page, sameAsGateway('private'), 10000, '筛选单聊')
    report.check('来源筛选：只列单聊，条数和网关一致', await only('private'), await text('[data-testid="msg-count"]'))
    await click('[data-testid="msg-source-all"]')

    // 实时：假网关每 5 秒经 WebSocket 推一条新消息
    await until(page, `/实时推送第 \\d+ 条/.test(document.querySelector('[data-testid="msg-table"] tbody tr.msg-row td:last-child')?.textContent ?? '')`, 15000, 'WebSocket 推送后新消息排到最上面')
    report.check('WebSocket 通知后新消息排到最上面，仍是最多 50 条', (await count('[data-testid="msg-table"] tbody tr.msg-row')) === 50 && (await count('[data-testid="msg-count"]')) === 1)

    await click('[data-testid="thumb"]')
    await until(page, "Boolean(document.querySelector('.el-image-viewer__wrapper img'))", 5000, '点缩略图打开大图')
    report.check('点缩略图能看大图', true)
    await click('.el-image-viewer__close')
    await until(page, `!document.querySelector('.el-image-viewer__wrapper')`, 5000, '关闭大图')

}

async function sectionAutoreply() {
    await until(page, shown('[data-testid="card-ai"]'), 15000, '自动回复页出现')
    await until(page, `document.querySelectorAll('[data-testid="chips-whitelist"] .chip').length === 3`, 10000, '名单显示名字')
    report.check('总开关、关键词开关默认按保存的设置显示', (await switchOn('[data-testid="switch-master"]')) === true && (await switchOn('[data-testid="switch-keyword"]')) === true)
    report.check('回复范围四选一，当前是"只回复白名单"', (await count('.scope-list .radio')) === 4 && (await page.evaluate(`document.querySelector('[data-testid="scope-whitelist"] input').checked`)))
    const chips = await page.evaluate(`Array.from(document.querySelectorAll('[data-testid="chips-whitelist"] .chip')).map((el) => el.textContent.replace(/\\s+/g, ' ').trim())`)
    report.check('名单里的 ID 换成了名字（群和联系人都认）', chips.join('|') === '产品交流群|王芳|张伟', chips)
    report.check('回复范围不是"白名单 / 黑名单"时，对应的名单变淡', (await page.evaluate(`document.querySelector('[data-testid="pick-whitelist"]').closest('.list-row').classList.contains('off')`)) === false && (await page.evaluate(`document.querySelector('[data-testid="pick-blacklist"]').closest('.list-row').classList.contains('off')`)) === true)

    await click('[data-testid="pick-blacklist"]')
    await until(page, `document.querySelectorAll('.pick[data-testid^="pick-"]').length === 60`, 10000, '选择联系人弹窗列出群和联系人')
    report.check('选择联系人弹窗：群在前、已选项预先勾上', (await text('[data-testid="picker-count"]')) === '已选 2 项' && (await page.evaluate(`document.querySelector('[data-testid="pick-room1@chatroom"]').closest('.pick').querySelector('input').checked`)) === false)
    await typeInto(page, '[data-testid="picker-search"]', '李娜')
    await until(page, `document.querySelectorAll('.pick[data-testid^="pick-"]').length === 1`, 5000, '搜索联系人')
    await check(page, '[data-testid="pick-wxid_li"] input')
    report.check('可以搜索，勾选后计数跟着变', (await text('[data-testid="picker-count"]')) === '已选 3 项', await text('[data-testid="picker-count"]'))
    await click('[data-testid="picker-type-group"]')
    await until(page, `document.querySelectorAll('.pick[data-testid^="pick-"]').length === 0`, 5000, '类型筛选')
    report.check('弹窗里可以按类型筛选（搜索词保留时群聊没有匹配）', /没有匹配的联系人/.test((await text('[data-testid="picker-list"]')) ?? ''))
    await click('[data-testid="picker-ok"]')
    await until(page, `!(${shown('[data-testid="dlg-picker"]')})`, 5000, '关闭选择弹窗')
    const black = await page.evaluate(`Array.from(document.querySelectorAll('[data-testid="chips-blacklist"] .chip')).map((el) => el.textContent.replace(/\\s+/g, ' ').trim())`)
    report.check('确定后带回选中的联系人', black.join('|') === '家庭群|赵敏|同事-李娜', black)
    await click('[data-testid="chip-remove-blacklist"]')
    await until(page, `document.querySelectorAll('[data-testid="chips-blacklist"] .chip').length === 2`, 5000, '移除一个联系人')
    report.check('点 × 移除名单里的联系人', true)
    await page.evaluate(`document.querySelector('[data-testid="scope-all"] input').click()`)
    await until(page, `document.querySelector('[data-testid="scope-all"] input').checked`, 5000, '切换回复范围')
    report.check('回复范围可以切换', (await page.evaluate(`document.querySelector('[data-testid="pick-blacklist"]').closest('.list-row').classList.contains('off')`)) === true)

    report.check('关键词列表显示已保存的两条', (await count('[data-testid="kw-table"] tbody tr')) === 2)
    await click('[data-testid="add-keyword"]')
    await until(page, shown('[data-testid="dlg-keyword"]'), 5000, '打开添加关键词')
    await click('[data-testid="kw-save"]')
    await until(page, shown('[data-testid="kw-err-keyword"]'), 3000, '空值提示')
    report.check('关键词、回复内容必填', (await count('[data-testid="kw-err-keyword"]')) === 1 && (await count('[data-testid="kw-err-reply"]')) === 1)
    await typeInto(page, '#kw-keyword', '运费')
    await typeInto(page, '#kw-reply', '满 99 包邮。')
    await click('[data-testid="kw-save"]')
    await until(page, `!(${shown('[data-testid="dlg-keyword"]')}) && document.querySelectorAll('[data-testid="kw-table"] tbody tr').length === 3`, 5000, '保存关键词')
    report.check('添加关键词后列表多一条', (await text('[data-testid="kw-row-3"]')).replace(/\s/g, '') === '运费满99包邮。编辑删除', await text('[data-testid="kw-row-3"]'))
    await click('[data-testid="add-keyword"]')
    await until(page, shown('[data-testid="dlg-keyword"]'), 3000, '再次打开添加关键词')
    await typeInto(page, '#kw-keyword', '价格')
    await typeInto(page, '#kw-reply', '重复的')
    expectHttp('POST', '/api/autoreply/keywords', 400)
    await click('[data-testid="kw-save"]')
    await until(page, shown('[data-testid="kw-server-error"]'), 5000, '服务端拒绝重复关键词')
    report.check('重复的关键词：把网关的原因显示在弹窗里，不关闭', /已经存在/.test((await text('[data-testid="kw-server-error"]')) ?? '') && (await page.evaluate(shown('[data-testid="dlg-keyword"]'))))
    await dialogButton('[data-testid="dlg-keyword"]', '取消')
    await click('[data-testid="kw-edit-1"]')
    await until(page, `${shown('[data-testid="dlg-keyword"]')} && document.querySelector('#kw-keyword').value === '价格'`, 5000, '打开编辑关键词')
    await typeInto(page, '#kw-reply', '您好，价目表见附件。')
    await click('[data-testid="kw-save"]')
    await until(page, `!(${shown('[data-testid="dlg-keyword"]')})`, 5000, '保存编辑')
    report.check('编辑关键词：回复内容更新', (await text('[data-testid="kw-row-1"]')).includes('您好，价目表见附件。'), await text('[data-testid="kw-row-1"]'))
    await click('[data-testid="kw-delete-2"]')
    await confirmBox()
    await until(page, `document.querySelectorAll('[data-testid="kw-table"] tbody tr').length === 2`, 5000, '删除关键词')
    report.check('删除关键词要先确认，删后列表少一条', (await count('[data-testid="kw-row-2"]')) === 0)

    report.check('AI 回复开关按保存的设置显示（关）', (await switchOn('[data-testid="switch-ai"]')) === false)
    await typeInto(page, '#ai-base', 'https://api.example.com/v1')
    await typeInto(page, '#ai-model', 'gpt-4o-mini')
    await typeInto(page, '#ai-key', 'sk-test')
    await click('[data-testid="ai-prompt-reset"]')
    const promptNow = await page.evaluate(`document.querySelector('#ai-prompt').value`)
    report.check('提示词可以改，"恢复默认"回到内置提示词', /聊天助手/.test(promptNow), promptNow?.slice(0, 20))
    await click('[data-testid="ai-test"]')
    await until(page, `/连接正常/.test(document.querySelector('[data-testid="ai-test-result"]')?.textContent ?? '')`, 10000, '测试 AI 连接')
    report.check('测试连接：显示模型的回答', /收到/.test((await text('[data-testid="ai-test-result"]')) ?? ''), await text('[data-testid="ai-test-result"]'))
    await click('[data-testid="ai-save"]')
    await until(page, `Array.from(document.querySelectorAll('.el-message')).some((el) => el.textContent.includes('AI 回复设置已保存'))`, 5000, '保存 AI 设置')
    await click('[data-testid="switch-ai"] .el-switch__core')
    await until(page, `document.querySelector('[data-testid="switch-ai"]').classList.contains('is-checked')`, 5000, '打开 AI 回复')
    report.check('保存后可以打开 AI 回复开关', true)
    await click('[data-testid="switch-master"] .el-switch__core')
    await until(page, `!document.querySelector('[data-testid="switch-master"]').classList.contains('is-checked')`, 5000, '关闭总开关')
    report.check('总开关关闭后，关键词和 AI 两块变淡', (await page.evaluate(`document.querySelector('[data-testid="card-kw"]').classList.contains('dim') && document.querySelector('[data-testid="card-ai"]').classList.contains('dim')`)))
    await click('[data-testid="switch-master"] .el-switch__core')
    await until(page, `document.querySelector('[data-testid="switch-master"]').classList.contains('is-checked')`, 5000, '重新打开总开关')

}

async function sectionSchedule() {
    await until(page, `document.querySelectorAll('[data-testid="task-table"] tbody tr[data-task]').length === 6`, 15000, '定时任务列表')
    report.check('任务列表：定时时间按"今天 / 月-日"显示，第二行是完整日期', (await cell('[data-testid="task-1"]', 0)) === `今天 18:30${TODAY}`, await cell('[data-testid="task-1"]', 0))
    const content = await cell('[data-testid="task-1"]', 1)
    report.check('消息内容：文本截断、图片和文件只显示文件名', content === '明早九点例会，请准时参加，会议链接稍…会议背景图.png会议纪要模板.docx', content)
    const status = [1, 2, 3, 4, 5, 6].map((id) => null)
    for (const id of [1, 2, 3, 4, 5, 6]) status[id - 1] = await text(`[data-testid="task-status-${id}"]`)
    report.check('状态：待执行 / 执行中 / 已完成 / 已完成 / 已取消 / 发送失败', status.join('|') === '待执行|执行中|已完成|已完成|已取消|发送失败', status)
    report.check('执行中的任务带进度条', (await page.evaluate(`Boolean(document.querySelector('[data-testid="task-2"] .progress'))`)))
    report.check('发送结果：联系人数 / 成功 / 失败 三个数字', (await text('[data-testid="task-result-3"]')) === '联系人数 35·成功 18·失败 17', await text('[data-testid="task-result-3"]'))
    report.check('待执行的任务显示"未到定时时间"，可以取消；已完成的只能查看', (await cell('[data-testid="task-1"]', 4)) === '未到定时时间' && (await count('[data-testid="task-cancel-1"]')) === 1 && (await count('[data-testid="task-cancel-3"]')) === 0)
    report.check('全部失败的任务显示原因和失败数', /微信未连接/.test((await cell('[data-testid="task-6"]', 3)) ?? '') && /失败 16/.test((await text('[data-testid="task-result-6"]')) ?? ''))

    await click('[data-testid="num-bad-3"]')
    await until(page, `${shown('[data-testid="dlg-record"]')} && document.querySelectorAll('[data-testid="dlg-record"] .rec-row').length === 17`, 10000, '打开发送记录（失败页）')
    const recRows = await page.evaluate(`({ ok: document.querySelector('[data-testid="rec-tab-ok"]').classList.contains('on'), bad: document.querySelector('[data-testid="rec-tab-bad"]').classList.contains('on'), all: document.querySelector('[data-testid="rec-tab-all"]').classList.contains('on'), cls: Array.from(document.querySelectorAll('[data-testid="dlg-record"] .rec-row')).every((el) => el.classList.contains('bad')) })`)
    report.check('点"失败 17"打开记录并停在失败页：17 条都是失败', recRows.bad && !recRows.ok && !recRows.all && recRows.cls, recRows)
    report.check('记录弹窗的副标题：时间、内容类型、联系人数', /图片 · 35 个联系人$/.test((await text('[data-testid="rec-sub"]')) ?? ''), await text('[data-testid="rec-sub"]'))
    report.check('失败原因显示在每个联系人后面', (await count('[data-testid="dlg-record"] .rec-row.bad .rec-status')) === 17)
    await click('[data-testid="rec-tab-ok"]')
    await until(page, `document.querySelectorAll('[data-testid="dlg-record"] .rec-row').length === 18`, 5000, '切到成功页')
    report.check('记录里可以切到 成功 / 全部', (await page.evaluate(`Array.from(document.querySelectorAll('[data-testid="dlg-record"] .rec-row')).every((el) => el.classList.contains('ok'))`)))
    await click('[data-testid="rec-tab-all"]')
    await until(page, `document.querySelectorAll('[data-testid="dlg-record"] .rec-row').length === 35`, 5000, '切到全部')
    await dialogButton('[data-testid="dlg-record"]', '关闭')
    await until(page, `!(${shown('[data-testid="dlg-record"]')})`, 5000, '关闭记录')

    await click('[data-testid="task-cancel-1"]')
    await confirmBox()
    await until(page, `/已取消/.test(document.querySelector('[data-testid="task-status-1"]')?.textContent ?? '')`, 5000, '取消任务')
    report.check('取消任务要先确认，状态变成已取消、不再有取消按钮、结果写"未发送"', (await count('[data-testid="task-cancel-1"]')) === 0 && (await cell('[data-testid="task-1"]', 4)) === '未发送', await cell('[data-testid="task-1"]', 4))
    await click('[data-testid="task-filter-pending"]')
    await until(page, `document.querySelectorAll('[data-testid="task-table"] tbody tr[data-task]').length === 0`, 5000, '筛选待执行')
    report.check('按状态筛选；没有任务时给空状态', /没有这类任务/.test((await text('[data-testid="task-table"] td.empty')) ?? ''))
    await click('[data-testid="task-filter-all"]')

    await click('[data-testid="new-task"]')
    await until(page, shown('[data-testid="dlg-task"]'), 5000, '打开新建定时消息')
    await click('[data-testid="nt-create"]')
    await until(page, shown('[data-testid="nt-err-content"]'), 3000, '空表单提示')
    report.check('空表单提交：提示至少一种内容、至少一个联系人；时间默认已填', (await count('[data-testid="nt-err-content"]')) === 1 && (await count('[data-testid="nt-err-contacts"]')) === 1 && (await count('[data-testid="nt-err-time"]')) === 0, await page.evaluate(`document.querySelector('#nt-date').value + ' ' + document.querySelector('#nt-time').value`))
    await typeInto(page, '#nt-text', '验收用的定时消息')
    await click('[data-testid="nt-pick-contact"]')
    await until(page, `document.querySelectorAll('.pick[data-testid^="pick-"]').length === 60`, 10000, '选择接收联系人')
    await check(page, '[data-testid="pick-wxid_wu"] input')
    await check(page, '[data-testid="pick-room2@chatroom"] input')
    await click('[data-testid="picker-ok"]')
    await until(page, `document.querySelectorAll('[data-testid="nt-contacts"] .chip').length === 2`, 5000, '带回联系人')
    report.check('选中的接收联系人显示成名字标签', (await text('[data-testid="nt-contacts"]'))?.replace(/\s+/g, '') === '客户-吴总技术讨论组', await text('[data-testid="nt-contacts"]'))
    await change(page, '#nt-time', '00:01')
    await click('[data-testid="nt-create"]')
    await until(page, shown('[data-testid="nt-err-time"]'), 5000, '过去的时间被拦下')
    report.check('时间不晚于现在：提交前拦下并说明', (await text('[data-testid="nt-err-time"]')) === '定时时间必须晚于现在' && (await count('[data-testid="nt-contacts"] .chip')) === 2, await text('[data-testid="nt-err-time"]'))
    await change(page, '#nt-time', '23:59')
    await click('[data-testid="nt-create"]')
    await until(page, `!(${shown('[data-testid="dlg-task"]')}) && document.querySelectorAll('[data-testid="task-table"] tbody tr[data-task]').length === 7`, 10000, '创建任务')
    report.check('创建后列表多一条待执行任务', (await text('[data-testid="task-7"]')).includes('验收用的定时消息') && /待执行/.test((await text('[data-testid="task-status-7"]')) ?? '') && (await cell('[data-testid="task-7"]', 2)) === '2 人')

}

async function sectionSettings() {
    await until(page, shown('[data-testid="card-notify"]'), 15000, '软件设置页出现')
    report.check('两个开关按保存的设置显示', (await switchOn('[data-testid="switch-auto-download"]')) === true && (await switchOn('[data-testid="switch-notify"]')) === true)
    await click('[data-testid="switch-auto-download"] .el-switch__core')
    await until(page, `!document.querySelector('[data-testid="switch-auto-download"]').classList.contains('is-checked')`, 5000, '关闭自动下载')
    await click('[data-testid="switch-auto-download"] .el-switch__core')
    await until(page, `document.querySelector('[data-testid="switch-auto-download"]').classList.contains('is-checked')`, 5000, '重新开启自动下载')
    report.check('开关改了立刻保存并提示', (await page.evaluate(`Array.from(document.querySelectorAll('.el-message')).some((el) => el.textContent.includes('自动下载已'))`)))
    const channels = await page.evaluate(`({ wecom: document.querySelector('[data-testid="switch-wecom"]').classList.contains('is-checked'), dingtalk: document.querySelector('[data-testid="switch-dingtalk"]').classList.contains('is-checked'), wecomValue: document.querySelector('[data-testid="webhook-wecom"]').value, dingtalkDisabled: document.querySelector('[data-testid="webhook-dingtalk"]').disabled })`)
    report.check('提醒方式：企业微信已启用并带地址；钉钉没启用时地址输入框不可用', channels.wecom && !channels.dingtalk && channels.wecomValue.startsWith('https://qyapi.weixin.qq.com/') && channels.dingtalkDisabled, channels)
    await click('[data-testid="test-wecom"]')
    await until(page, `/已发送/.test(document.querySelector('[data-testid="test-result-wecom"]')?.textContent ?? '')`, 5000, '发送测试通知')
    report.check('发送测试：提示已发送', true)
    await click('[data-testid="switch-dingtalk"] .el-switch__core')
    report.check('没有保存的改动之前"保存"不可点，改了提醒方式后可点', await page.evaluate(`!document.querySelector('[data-testid="save-notify"]').disabled`))
    expectHttp('PUT', '/api/settings', 400)
    await click('[data-testid="save-notify"]')
    await until(page, `Array.from(document.querySelectorAll('.el-message--error')).some((el) => el.textContent.includes('Webhook'))`, 5000, '没填地址被拒绝')
    report.check('启用提醒方式但没填地址：显示网关拒绝的原因', true)
    await typeInto(page, '[data-testid="webhook-dingtalk"]', 'https://oapi.dingtalk.com/robot/send?access_token=bad-token')
    expectHttp('POST', '/api/settings/notify/test', 502)
    await click('[data-testid="test-dingtalk"]')
    await until(page, `/发送失败/.test(document.querySelector('[data-testid="test-result-dingtalk"]')?.textContent ?? '')`, 5000, '测试失败')
    report.check('地址可以先测再保存；失败时显示原因', true)
    await typeInto(page, '[data-testid="webhook-dingtalk"]', 'https://oapi.dingtalk.com/robot/send?access_token=ok')
    await click('[data-testid="save-notify"]')
    await until(page, `document.querySelector('[data-testid="save-notify"]').disabled`, 5000, '保存成功')
    report.check('保存成功后"保存"按钮回到不可点', true)
    const about = await text('[data-testid="about"]')
    report.check('关于：客户端版本、适配的微信版本、网关地址', about === `客户端 0.1.0 · 适配微信 4.1.12.55 · 网关 ${GATEWAY}`, about)
}
