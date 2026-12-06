// 场景一：以 WXHOOK_CLIENT_NO_SPAWN=1 启动的客户端（只检测，不启动也不结束任何进程）。
// 验收启动流程 + 主界面骨架：环境检测 → 停在"立即开始"等用户点 → 复用已在运行的服务 → 进入主界面 → 四个导航都能切换。
import { PAGE_FACTS, connect, enterWhenReady, reporter, shown, until } from './cdp.mjs'

// 网关端口：默认 8765；对着假网关跑时用 WXHOOK_CLIENT_PORT=8876
const GATEWAY = `127.0.0.1:${process.env.WXHOOK_CLIENT_PORT || '8765'}`
const START_NOW = '[data-testid="start-now"]'

const page = await connect()
const report = reporter()
try {
  // 脚本可能比界面启动得晚：启动页只在它还没走完时才检查
  await until(page, `location.hash.startsWith('#/main') || Boolean(document.querySelector('[data-testid^="guide-"]')) || ${shown(START_NOW)}`, 60000, '启动页就绪、进入主界面或出现引导')

  if (await page.evaluate(shown(START_NOW))) {
    let facts = await page.evaluate(PAGE_FACTS)
    report.check('环境检测通过后停在启动页，不自动进入主界面', !facts.hash.startsWith('#/main') && facts.phase === 'env-ok', { hash: facts.hash, phase: facts.phase })
    report.check('五项检测全部通过后才出现"立即开始"', facts.envRows.length === 5 && facts.envRows.every((row) => row.cls.includes(' ok')), facts.envRows.map((row) => row.cls))
    report.check('按钮文字是"立即开始"', (await page.evaluate(`document.querySelector('${START_NOW}').textContent.trim()`)) === '立即开始')
    await new Promise((resolve) => setTimeout(resolve, 2000))
    report.check('停在这一屏等待：过了 2 秒仍然没有自动往下走', (await page.evaluate(shown(START_NOW))) && !(await page.evaluate(`location.hash.startsWith('#/main')`)))

    await page.evaluate(`document.querySelector('[data-testid="recheck"]').click(), true`)
    await until(page, `${shown(START_NOW)} && document.querySelector('[data-testid="startup"]')?.dataset.phase === 'env-ok'`, 30000, '重新检测后回到"立即开始"')
    report.check('这一屏可以"重新检测"，检测完仍然停在"立即开始"', true)

    // 自绘标题栏：窗口没有系统标题栏，启动页顶部留了一条拖动窗口的区域，右上角是三个窗口按钮
    const frameless = await page.evaluate(`window.wxhook.app.info().then((info) => info.frameless)`)
    const startupBar = await page.evaluate(`(() => {
      const band = document.querySelector('.startup > .titleband')
      const r = band?.getBoundingClientRect()
      return { region: band ? getComputedStyle(band).getPropertyValue('-webkit-app-region') : null, rect: r ? { top: Math.round(r.top), left: Math.round(r.left), w: Math.round(r.width), h: Math.round(r.height) } : null, inner: window.innerWidth }
    })()`)
    report.check('窗口没有系统标题栏（frameless）', frameless === true, frameless)
    report.check('启动页顶部有一条拖动窗口的区域，贴着窗口上沿、横向撑满', startupBar.region === 'drag' && startupBar.rect?.top === 0 && startupBar.rect.w === startupBar.inner && startupBar.rect.h === 36, startupBar)
  }

  await enterWhenReady(page)          // 替用户点"立即开始"，等到进入主界面或出现引导

  let facts = await page.evaluate(PAGE_FACTS)
  report.check('预加载暴露了 window.wxhook', Array.isArray(facts.bridge) && facts.bridge.includes('procs') && facts.bridge.includes('env'), facts.bridge)
  report.check('点"立即开始"后进入了主界面', facts.shell && facts.hash.startsWith('#/main'), { hash: facts.hash, guides: facts.guides })

  const weixin = facts.statusbar['st-weixin']
  const keys = facts.statusbar['st-keys']
  const server = facts.statusbar['st-server']
  const connector = facts.statusbar['st-connector']
  report.check('状态栏：微信已连接并带版本号', weixin?.text.includes('4.1.12.55') && weixin.text.includes('已连接') && weixin.cls.includes(' ok'), weixin)
  report.check('状态栏：解密密钥显示 已解出/总数', /^解密密钥 \d+\/\d+$/.test(keys?.text ?? ''), keys)
  report.check('状态栏：网关地址可见', (server?.text ?? '').includes(GATEWAY) && !server.cls.includes('dim'), server)
  // 连接器的显示和实际状态一致：有连接器在跑（或被复用）→ 运行中；只检测模式且没有连接器 → 未运行
  const connectorState = await page.evaluate(`(async () => (await window.wxhook.procs.snapshot()).connector.state)()`)
  const connectorShown = ['running', 'reused'].includes(connectorState) ? /运行中|复用/.test(connector?.text ?? '') : connector?.text === '连接器 未运行'
  report.check(`状态栏：连接器的显示和实际状态一致（${connectorState}）`, connectorShown, connector)
  report.check('没有掉线 / 密钥未获取提示条（本机在线且有密钥）', facts.banners.length === 0, facts.banners)

  report.check('左侧导航有四项，默认停在消息', facts.rail.length === 4 && facts.rail[0].active && facts.rail[0].text === '消息', facts.rail)
  const brand = await page.evaluate(`(() => {
    const el = document.querySelector('.rail-brand')
    if (!el) return null
    const mark = el.querySelector('.rail-brand-mark')
    const icon = mark?.querySelector('svg[data-icon="robot"]')
    const r = icon?.getBoundingClientRect()
    return { tag: el.tagName, inNav: Boolean(el.closest('nav')), cursor: getComputedStyle(el).cursor,
             markBg: mark ? getComputedStyle(mark).backgroundColor : null,
             icon: icon && r ? { w: Math.round(r.width), h: Math.round(r.height), fill: icon.querySelector('rect')?.getAttribute('fill') ?? null } : null,
             name: el.querySelector('.rail-brand-name')?.textContent ?? null, divider: Boolean(document.querySelector('.rail-divider')) }
  })()`)
  const activeBg = await page.evaluate(`getComputedStyle(document.querySelector('.rail-item.active .rail-icon')).backgroundColor`)
  const activeShape = await page.evaluate(`(() => { const cs = getComputedStyle(document.querySelector('.rail-item.active .rail-icon')); return { w: document.querySelector('.rail-item.active .rail-icon').offsetWidth, h: document.querySelector('.rail-item.active .rail-icon').offsetHeight, r: cs.borderRadius } })()`)
  report.check(
    '侧边栏顶部是品牌标识而不是按钮：不在导航里、鼠标不是手型、带名称和分隔线',
    brand && brand.tag === 'DIV' && !brand.inNav && brand.cursor !== 'pointer' && brand.name === 'wxhook' && brand.divider,
    brand
  )
  // 程序图标是 BrandMark 画的 SVG：22×22、方砖用渐变填充，外层没有底色（尺寸是否合适等细节在 accept_tray.mjs 里查）
  report.check(
    '品牌标识是程序图标（22×22 的机器人），和选中的导航项长得不一样（没有底色的小图标 vs 浅色宽胶囊）',
    brand?.icon?.w === 22 && brand?.icon?.h === 22 && /^url\(#wxhook-tile-/.test(brand?.icon?.fill ?? '') && brand?.markBg !== activeBg && activeShape.w > 40,
    { brandBg: brand?.markBg, icon: brand?.icon, activeBg, activeShape }
  )
  report.check('导航里只有四个按钮（品牌标识不算导航项）', (await page.evaluate(`document.querySelectorAll('nav.rail-nav > button.rail-item').length`)) === 4)

  // ---- 自绘标题栏（主界面）：顶部一条是拖动区域，右上角是最小化 / 最大化 / 关闭 ----
  const bar = await page.evaluate(`(() => {
    const region = (el) => (el ? getComputedStyle(el).getPropertyValue('-webkit-app-region') : null)
    const rect = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const r = el.getBoundingClientRect()
      return { left: Math.round(r.left), top: Math.round(r.top), right: Math.round(r.right), w: Math.round(r.width), h: Math.round(r.height) }
    }
    return {
      inner: [window.innerWidth, window.innerHeight],
      bandRegion: region(document.querySelector('.page > .titleband')),
      band: rect('.page > .titleband'),
      brandRegion: region(document.querySelector('.rail-brand')),
      brand: rect('.rail-brand'),
      controlsRegion: region(document.querySelector('[data-testid="win-controls"]')),
      min: rect('[data-testid="win-min"]'), max: rect('[data-testid="win-max"]'), close: rect('[data-testid="win-close"]'),
      tags: ['win-min', 'win-max', 'win-close'].map((id) => document.querySelector('[data-testid="' + id + '"]')?.tagName ?? null)
    }
  })()`)
  report.check('顶部一条和左上角的品牌标识是拖动窗口的区域', bar.bandRegion === 'drag' && bar.brandRegion === 'drag' && bar.brand?.top === 0 && bar.band?.top === 0, { bandRegion: bar.bandRegion, brandRegion: bar.brandRegion, band: bar.band, brand: bar.brand })
  report.check('窗口按钮不随拖动区域走（点了有反应），是三个按钮，各 46×36', bar.controlsRegion === 'no-drag' && bar.tags.join() === 'BUTTON,BUTTON,BUTTON' && [bar.min, bar.max, bar.close].every((r) => r && r.w === 46 && r.h === 36), bar)
  report.check(
    '三个按钮贴着窗口右上角：最小化、最大化、关闭从左到右，关闭在最右、紧贴上沿和右沿',
    bar.min.left < bar.max.left && bar.max.left < bar.close.left && bar.close.right === bar.inner[0] && bar.close.top === 0 && bar.min.top === 0,
    bar
  )

  for (const [index, name] of ['自动回复', '定时消息', '软件设置'].entries()) {
    const id = ['autoreply', 'schedule', 'settings'][index]
    await page.evaluate(`document.querySelector('[data-testid="nav-${id}"]').click()`)
    await until(page, `location.hash === '#/main/${id}' && document.querySelector('.appbar h1')?.textContent === '${name}'`, 5000, `切换到${name}`)
  }
  facts = await page.evaluate(PAGE_FACTS)
  report.check('四个页面都能切换，标题跟着变', facts.h1 === '软件设置' && facts.rail[3].active, { h1: facts.h1 })

  report.check('页面没有未捕获异常 / 控制台错误 / 内容安全策略拦截', page.problems.length === 0, page.problems)
} catch (e) {
  report.check('脚本执行中断：' + (e instanceof Error ? e.message : String(e)), false, e instanceof Error ? e.stack.split('\n').slice(0, 3) : e)
} finally {
  page.close()
}
process.exit(report.summary() ? 0 : 1)
