import { app } from 'electron'
import { existsSync } from 'node:fs'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import type { AppInfo } from '../shared/types'
import { registerIpc } from './ipc'
import { findPython, locateProjectRoot } from './paths'
import { ProcManager } from './procs'
import { SettingsStore } from './settings'

export const DEFAULT_SERVER_PORT = 8765

/** 打包版三个命令行 exe 的路径（PyInstaller 产物，见 packaging/wxhook-tool.spec）。 */
export interface PackagedTools {
  server: string
  gateway: string
  envcheck: string
}

/**
 * 打包模式下三个 exe 所在的目录：客户端安装目录里的 resources/bin（electron-builder 的 extraResources）。
 * 也可以用环境变量 WXHOOK_TOOL_DIR 指向 PyInstaller 的产物目录，在开发机上测"打包模式"。
 * 找不到返回 null：按开发模式走 venv 里的 python。
 */
function findToolDir(): string | null {
  const candidates = [process.env.WXHOOK_TOOL_DIR, app.isPackaged ? join(process.resourcesPath, 'bin') : '']
  for (const dir of candidates) {
    if (dir && existsSync(join(dir, 'wxhook-server.exe'))) return dir
  }
  return null
}

export interface AppContext {
  /** 项目根目录；找不到时为 null（界面提示从项目目录启动）。打包模式下不需要，为 null */
  root: string | null
  /** 项目虚拟环境里的 Python；找不到时为 null。打包模式下不需要，为 null */
  python: string | null
  /** 打包版三个命令行 exe；开发模式为 null（用 venv 的 python） */
  tool: PackagedTools | null
  /** 打包模式的数据目录（客户端 exe 所在目录，logs/ 落在这里），以 WXHOOK_APP_DIR 传给子进程 */
  appDir: string | null
  settings: SettingsStore
  procs: ProcManager
  spawnDisabled: boolean
  dev: boolean
  info(): AppInfo
}

function serverPort(): number {
  const raw = Number(process.env.WXHOOK_CLIENT_PORT)
  return Number.isInteger(raw) && raw > 0 && raw < 65536 ? raw : DEFAULT_SERVER_PORT
}

/** 客户端版本号：以 client/package.json 为准。直接用文件路径启动主脚本时 app.getVersion() 给的是 Electron 自己的版本。 */
function appVersion(): string {
  try {
    const pkg = JSON.parse(readFileSync(join(__dirname, '..', '..', 'package.json'), 'utf8')) as { version?: unknown }
    return typeof pkg.version === 'string' && pkg.version ? pkg.version : app.getVersion()
  } catch {
    return app.getVersion()
  }
}

/** 入口（index.ts）里和窗口、托盘有关的回调。窗口和托盘在入口里管，这里只把它们接进接口层 */
export interface AppHooks {
  /** 托盘图标是否创建成功 */
  hasTray(): boolean
  /**
   * 界面应答"退出确认框要弹出来了"，带请求的编号。返回这次请求是否还有效：
   * 主进程等不到应答时已经改用系统确认框的，就不该界面再弹一个（见 index.ts）
   */
  quitAcked(id: number): boolean
}

/** 组装主进程的各个部件并登记接口。app ready 之后调用。 */
export function createApp(hooks: AppHooks): AppContext {
  const dev = Boolean(process.env.ELECTRON_RENDERER_URL)
  // 第一期只支持从项目目录启动：依次看环境变量 WXHOOK_ROOT、当前工作目录、应用目录、编译产物目录。
  // 打包版没有项目目录可找（root/python 为 null），改用 resources/bin 下的三个 exe
  const root = locateProjectRoot([process.env.WXHOOK_ROOT, process.cwd(), app.getAppPath(), __dirname])
  const python = root ? findPython(root) : null
  const spawnDisabled = process.env.WXHOOK_CLIENT_NO_SPAWN === '1'
  const toolDir = findToolDir()
  const tool: PackagedTools | null = toolDir
    ? { server: join(toolDir, 'wxhook-server.exe'), gateway: join(toolDir, 'wxhook-gateway.exe'), envcheck: join(toolDir, 'wxhook-envcheck.exe') }
    : null
  // 数据目录（logs/）：打包版就是客户端 exe 所在的目录（便携版解压在哪就在哪写）
  const appDir = tool ? dirname(app.getPath('exe')) : null
  const settings = new SettingsStore(join(app.getPath('userData'), 'settings.json'))
  const procs = new ProcManager({
    root: root ?? process.cwd(),
    python: python ?? 'python',
    tool,
    appDir,
    weixinDir: settings.get().weixinDir,
    serverPort: serverPort(),
    spawnDisabled
  })
  const ctx: AppContext = {
    root,
    python,
    tool,
    appDir,
    settings,
    procs,
    spawnDisabled,
    dev,
    info: () => ({
      platform: process.platform,
      root: root ?? '',
      python: python ?? '',
      version: appVersion(),
      frameless: process.platform !== 'darwin',
      tray: hooks.hasTray(),
      serverPort: procs.opts.serverPort,
      spawnDisabled,
      dev,
      versions: { electron: process.versions.electron ?? '', chrome: process.versions.chrome ?? '', node: process.versions.node ?? '' }
    })
  }
  registerIpc(ctx, hooks)
  return ctx
}
