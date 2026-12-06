import { BrowserWindow, app, dialog, ipcMain, shell } from 'electron'
import type { AppSettings, ProcName } from '../shared/types'
import type { AppContext, AppHooks } from './app'
import { runEnvCheck } from './envcheck'

function mainWindow(): BrowserWindow | undefined {
  return BrowserWindow.getAllWindows()[0]
}

/** 渲染层能调用的全部操作（contextBridge 暴露的每个方法对应这里的一个 handle）。 */
export function registerIpc(ctx: AppContext, hooks: AppHooks): void {
  ipcMain.handle('app:info', (): unknown => ctx.info())

  ipcMain.handle('app:quit', () => {
    app.quit()
  })

  // 托盘右键菜单点了"退出"：主进程先显示窗口，再请界面弹确认框（app:request-quit，带一个编号）。
  // 界面收到后带着编号在这里应答；返回 false 说明这次请求已经改由系统的确认框处理，界面不用再弹
  ipcMain.handle('app:quitAck', (_event, id: unknown) => hooks.quitAcked(typeof id === 'number' ? id : -1))

  ipcMain.handle('app:openExternal', (_event, url: unknown) => {
    if (typeof url !== 'string' || !/^https?:\/\//i.test(url)) {
      throw new Error('只允许打开 http / https 链接')
    }
    return shell.openExternal(url)
  })

  ipcMain.handle('env:check', (_event, payload: { exe?: string | null } | undefined): Promise<unknown> => {
    // 打包模式用 resources/bin 里的 wxhook-envcheck.exe，开发模式用项目 venv 的 python
    if (!ctx.tool && !ctx.root) {
      return Promise.resolve({
        ok: false,
        error: 'internal',
        message: '找不到项目根目录：请在 wxhook4.1 项目目录下启动客户端，或设置环境变量 WXHOOK_ROOT'
      })
    }
    if (!ctx.tool && !ctx.python) {
      return Promise.resolve({
        ok: false,
        error: 'internal',
        message: `找不到项目虚拟环境里的 Python（${ctx.root}\\.venv）：请先按 README 创建虚拟环境，或设置环境变量 WXHOOK_PYTHON`
      })
    }
    return runEnvCheck(
      { root: ctx.root, python: ctx.python, tool: ctx.tool?.envcheck ?? null, appDir: ctx.appDir },
      payload?.exe ?? null
    )
  })

  ipcMain.handle('env:pickDir', async (): Promise<string | null> => {
    const picked = await dialog.showOpenDialog(mainWindow() as BrowserWindow, {
      title: '选择微信安装目录',
      properties: ['openDirectory']
    })
    return picked.canceled ? null : (picked.filePaths[0] ?? null)
  })

  ipcMain.handle('settings:get', (): AppSettings => ctx.settings.get())

  ipcMain.handle('settings:set', (_event, patch: Partial<AppSettings>): AppSettings => {
    const next = ctx.settings.update(patch)
    ctx.procs.setWeixinDir(next.weixinDir)
    return next
  })

  ipcMain.handle('procs:snapshot', () => ctx.procs.snapshot())
  ipcMain.handle('procs:detect', () => ctx.procs.detect())
  ipcMain.handle('procs:startServer', () => ctx.procs.startServer())
  ipcMain.handle('procs:replaceServer', () => ctx.procs.replaceServer())
  ipcMain.handle('procs:startConnector', (_event, payload: { noRestart?: boolean } | undefined) =>
    ctx.procs.startConnector({ noRestart: payload?.noRestart !== false })
  )
  ipcMain.handle('procs:captureKeys', () => ctx.procs.captureKeys())
  ipcMain.handle('procs:stop', async (_event, payload: { name: ProcName; includeReused?: boolean }) => {
    await ctx.procs.stop(payload.name, { includeReused: Boolean(payload.includeReused) })
    return ctx.procs.snapshot()
  })

  ipcMain.handle('dialog:pickFile', async (_event, payload: { kind?: 'image' | 'file'; title?: string }) => {
    const image = payload.kind === 'image'
    const picked = await dialog.showOpenDialog(mainWindow() as BrowserWindow, {
      title: payload.title ?? (image ? '选择图片' : '选择文件'),
      properties: ['openFile'],
      filters: image
        ? [
            { name: '图片', extensions: ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'] },
            { name: '所有文件', extensions: ['*'] }
          ]
        : [{ name: '所有文件', extensions: ['*'] }]
    })
    return picked.canceled ? null : (picked.filePaths[0] ?? null)
  })

  // ---- 自绘标题栏：窗口没有系统边框，最小化 / 最大化 / 关闭由界面上的按钮经这里执行 ----
  ipcMain.handle('window:minimize', () => mainWindow()?.minimize())
  ipcMain.handle('window:toggleMaximize', () => {
    const win = mainWindow()
    if (!win) return false
    if (win.isMaximized()) win.unmaximize()
    else win.maximize()
    return win.isMaximized()
  })
  ipcMain.handle('window:isMaximized', () => mainWindow()?.isMaximized() ?? false)
  // 和点系统标题栏上的关闭按钮是同一条路径。有托盘时这次关闭在 index.ts 里被拦下、窗口收进托盘；
  // 没有托盘时窗口真的关闭 → window-all-closed → before-quit 里结束自己启动的进程
  ipcMain.handle('window:close', () => mainWindow()?.close())
  app.on('browser-window-created', (_event, win) => {
    // 最大化 / 还原不一定来自界面按钮（双击标题栏、Win + 方向键、拖到屏幕边缘）：状态一变就告诉界面换图标
    const send = (): void => {
      if (!win.isDestroyed()) win.webContents.send('window:maximized', win.isMaximized())
    }
    win.on('maximize', send)
    win.on('unmaximize', send)
  })

  // 进程状态与连接器输出推给界面
  ctx.procs.onPush((push) => {
    for (const win of BrowserWindow.getAllWindows()) {
      if (!win.isDestroyed()) win.webContents.send('procs:push', push)
    }
  })
}
