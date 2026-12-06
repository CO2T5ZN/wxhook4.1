import { BrowserWindow, Tray, app, dialog, net, protocol, shell } from 'electron'
import { mkdirSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import type { AppContext } from './app'
import { createApp } from './app'
import { Lifecycle } from './lifecycle'
import { WINDOW_ICON, createTray } from './tray'

// 开发时 electron-vite 注入渲染层地址；没有就是打包 / preview 模式，用自定义协议加载
const DEV_URL = process.env.ELECTRON_RENDERER_URL
const PROTOCOL = 'app'
const RENDERER_DIR = join(__dirname, '../renderer')

// 自定义协议要在 app ready 之前登记成"标准、安全"的来源，页面里的相对路径和 fetch 才正常
protocol.registerSchemesAsPrivileged([
  { scheme: PROTOCOL, privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } }
])

// 联调用：给验证实例指定一个独立的数据目录，下面的单实例锁就不会和用户正在用的那个实例冲突。
// 必须和 WXHOOK_CLIENT_NO_SPAWN=1 一起用——否则两个客户端会各管一份连接器，单实例锁防的正是这件事。
if (process.env.WXHOOK_CLIENT_USER_DATA) {
  mkdirSync(process.env.WXHOOK_CLIENT_USER_DATA, { recursive: true })
  app.setPath('userData', process.env.WXHOOK_CLIENT_USER_DATA)
}

// 任务栏和系统通知靠它认出这是哪一个程序（否则都算在 electron.exe 头上）
app.setAppUserModelId('com.wxhook.client')

if (!app.requestSingleInstanceLock()) {
  // 第二个实例直接退出：两个客户端会各管一份连接器，重复注入会让微信崩溃
  app.quit()
} else {
  let ctx: AppContext | null = null
  let tray: Tray | null = null
  /** 退出前结束自己启动的子进程这件事只做一次 */
  let stopping = false
  // 有了托盘，关闭窗口只是收进托盘，退出程序才结束进程
  const lifecycle = new Lifecycle({ hasTray: () => tray !== null })

  const mainWindow = (): BrowserWindow | undefined => BrowserWindow.getAllWindows()[0]

  const createWindow = (): BrowserWindow => {
    // Windows / Linux 不用系统标题栏（和界面风格不搭）：frame: false，窗口按钮和可拖动区域由界面自己画。
    // thickFrame 默认保留，所以窗口仍有阴影和圆角，拖到屏幕边缘能分屏，边缘能拉伸，双击拖动区域能最大化。
    // macOS 保留系统的红绿灯按钮（隐藏标题栏、按钮悬在左上角），界面不画自己的按钮。
    const systemButtons = process.platform === 'darwin'
    const win = new BrowserWindow({
      width: 1280,
      height: 800,
      minWidth: 980,
      minHeight: 640,
      show: false,
      frame: systemButtons,
      ...(systemButtons ? { titleBarStyle: 'hiddenInset' as const } : {}),
      autoHideMenuBar: true,
      title: 'wxhook 客户端',
      // 窗口、任务栏、Alt + Tab 里的图标。里面带 16–256 各档尺寸，系统按显示位置挑一档
      icon: WINDOW_ICON,
      backgroundColor: '#EDF2EF',
      webPreferences: {
        preload: join(__dirname, '../preload/index.js'),
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false
      }
    })
    win.once('ready-to-show', () => win.show())
    // Windows 关机 / 注销：之后窗口的关闭是系统要求的，不再拦下来收进托盘
    win.on('session-end', () => lifecycle.requestQuit())
    win.on('close', (event) => {
      // 用户点的是"关闭窗口"：收进托盘，程序继续在后台运行。真正退出时（onClose 返回 quit）放行
      if (lifecycle.onClose() === 'quit') return
      event.preventDefault()
      win.hide()
      // 第一次收进托盘时提示一次，不然会以为程序已经退出了
      if (lifecycle.noteHidden() && tray) {
        tray.displayBalloon({
          iconType: 'info',
          title: 'wxhook 客户端',
          content: '程序还在后台运行。单击托盘图标可以重新打开，右键托盘图标可以退出。'
        })
      }
    })
    // 界面里点到的外链交给系统浏览器；应用窗口自己不跳到别的站点
    win.webContents.setWindowOpenHandler(({ url }) => {
      if (/^https?:\/\//i.test(url)) void shell.openExternal(url)
      return { action: 'deny' }
    })
    win.webContents.on('will-navigate', (event, url) => {
      const allowed = DEV_URL ? url.startsWith(DEV_URL) || url.startsWith(`${PROTOCOL}://`) : url.startsWith(`${PROTOCOL}://`)
      if (!allowed) event.preventDefault()
    })
    if (DEV_URL) {
      void win.loadURL(DEV_URL)
      if (process.env.WXHOOK_CLIENT_DEVTOOLS === '1') win.webContents.openDevTools({ mode: 'detach' })
    } else {
      void win.loadURL(`${PROTOCOL}://wxhook/index.html`)
    }
    return win
  }

  /** 把主窗口摆到用户面前：最小化的还原，收在托盘里的显示出来，最后把焦点给它 */
  function showWindow(): void {
    const win = mainWindow()
    if (!win) {
      createWindow()
      return
    }
    if (win.isMinimized()) win.restore()
    if (!win.isVisible()) win.show()
    win.focus()
  }

  /** 系统的确认框。只在界面接不了退出确认时用（页面还没加载好、窗口刚建出来） */
  async function confirmQuitNatively(): Promise<void> {
    const win = mainWindow()
    if (!win) {
      app.quit()
      return
    }
    const { response } = await dialog.showMessageBox(win, {
      type: 'warning',
      title: '退出程序',
      message: '退出 wxhook 客户端？',
      detail: '退出后，由客户端启动的连接器和网关会一并停止。',
      buttons: ['退出', '取消'],
      defaultId: 0,
      cancelId: 1,
      noLink: true
    })
    if (response === 0) app.quit()
  }

  let quitSeq = 0
  /** 发给界面的那次"请求退出"。界面应答要带着同一个编号，对得上才撤掉兜底计时 */
  let quitPending: { id: number; timer: NodeJS.Timeout } | null = null

  /** 托盘右键菜单的"退出"：把窗口显示出来，由界面弹确认框（和界面上其它确认框一个样式） */
  function requestQuit(): void {
    showWindow()
    const win = mainWindow()
    if (!win) {
      void confirmQuitNatively()
      return
    }
    const id = ++quitSeq
    if (quitPending) clearTimeout(quitPending.timer)
    // 界面收到后马上应答（quitAcked，经 ipc.ts）。等不到应答说明页面还没加载好：改用系统的确认框，不让"退出"点了没反应
    quitPending = {
      id,
      timer: setTimeout(() => {
        if (quitPending?.id !== id) return
        quitPending = null
        void confirmQuitNatively()
      }, 3000)
    }
    win.webContents.send('app:request-quit', id)
  }

  /** 界面应答。返回这次请求是否还有效：已经改用系统确认框的（界面迟迟没应答）就不再让界面弹确认框 */
  function quitAcked(id: number): boolean {
    if (!quitPending || quitPending.id !== id) return false
    clearTimeout(quitPending.timer)
    quitPending = null
    return true
  }

  // 再启动一次 = 想把窗口找回来（尤其是收在托盘里的时候）。第二个实例拿不到单实例锁，发完这个事件就退出
  app.on('second-instance', showWindow)

  app.whenReady().then(() => {
    ctx = createApp({ hasTray: () => tray !== null, quitAcked })
    protocol.handle(PROTOCOL, (request) => {
      const { pathname } = new URL(request.url)
      const rel = pathname === '/' ? 'index.html' : decodeURIComponent(pathname).replace(/^\/+/, '')
      const file = join(RENDERER_DIR, rel)
      // 只允许读渲染层目录里的文件（路径里带 .. 的一律拒绝）
      if (!file.startsWith(RENDERER_DIR)) return new Response('Not Found', { status: 404 })
      return net.fetch(pathToFileURL(file).toString())
    })
    // 托盘先于窗口建好：窗口的关闭逻辑和界面读到的 AppInfo.tray 都以它为准
    tray = createTray({ show: showWindow, quit: requestQuit })
    createWindow()
    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow()
    })
  })

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') app.quit()
  })

  app.on('before-quit', (event) => {
    // 退出前先结束自己启动的两个子进程（复用的不动），结束完再真正退出
    if (stopping || !ctx) return
    stopping = true
    // 之后窗口的关闭是退出的一部分：不再收进托盘，否则关不掉窗口，退出流程走不完
    lifecycle.requestQuit()
    event.preventDefault()
    void ctx.procs
      .stopOwned()
      .catch(() => undefined)
      .finally(() => app.quit())
  })

  app.on('will-quit', () => tray?.destroy())

  // 验收用（WXHOOK_CLIENT_DEBUG_HOOKS=1）：把托盘菜单调用的两个动作挂到全局变量上，
  // 配合主进程调试端口（--inspect）可以对着真实窗口走一遍"托盘退出 → 确认框 → 退出"。
  // win() 暴露主窗口本身，验收脚本用它从主进程侧调 webContents / setBounds 之类的接口。平时不开。
  if (process.env.WXHOOK_CLIENT_DEBUG_HOOKS === '1') {
    ;(globalThis as Record<string, unknown>).__wxhook = {
      requestQuit,
      showWindow,
      win: () => mainWindow()
    }
  }
}
