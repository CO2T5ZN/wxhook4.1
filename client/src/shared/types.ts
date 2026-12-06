/**
 * 主进程、预加载、渲染层共用的类型。纯类型声明，不产生运行时代码。
 */

/** python -m wxhook.envcheck --json 的结果 */
export interface EnvCheck {
  ok: boolean
  /** weixin_not_found 没找到微信 / invalid_dir 手选的目录不对 / internal 检测本身出错 */
  error: string | null
  message: string | null
  exe: string | null
  install_root: string | null
  version: string | null
  version_dirs: string[]
  supported_version: string
  version_ok: boolean
  version_message: string | null
  dll_sha256_match: boolean | null
  weixin_pid: number | null
  updater: string[]
  storage_root: string | null
  storage_error: string | null
  wxid: string
  keys: { solved: number; total: number }
  download_url: string
}

export type ProcName = 'connector' | 'server'
/** stopped 没启动 / starting 启动中 / running 运行中 / reused 复用了已经在跑的 / exited 已退出 / failed 启动失败 */
export type ProcState = 'stopped' | 'starting' | 'running' | 'reused' | 'exited' | 'failed'

export interface ProcStatus {
  name: ProcName
  state: ProcState
  /** 是否由本客户端启动（退出客户端时只结束自己启动的） */
  owned: boolean
  detail: string
  exitCode?: number | null
  /** 连接器附加到的微信主进程 PID（附加成功后才有） */
  pid?: number
  /** 失败原因。outdated：端口上运行的是旧版本的网关服务，需要结束后由客户端重新启动 */
  reason?: 'outdated'
}

export interface ProcsSnapshot {
  connector: ProcStatus
  server: ProcStatus
}

export type CaptureStep = 'closed' | 'launched' | 'waiting-login' | 'login'

/** 连接器标准输出里整理出来的事件 */
export type ConnectorEvent =
  | { type: 'log'; text: string }
  | { type: 'step'; step: CaptureStep; pid?: number; ok?: boolean }
  | { type: 'attached'; pid: number; solved: number; total: number }
  | { type: 'key'; db: string }
  | { type: 'progress'; solved: number; total: number }
  | { type: 'need-key'; solved: number; total: number }
  | { type: 'ready' }
  | { type: 'detached'; reason: string; crash: string }
  | { type: 'exited'; code: number | null }

export interface AppSettings {
  /** 用户手选的微信安装目录（或 Weixin.exe），之后启动两个进程时都以 WXHOOK_EXE 传进去 */
  weixinDir?: string
}

export interface AppInfo {
  platform: NodeJS.Platform
  root: string
  python: string
  /** 客户端版本号（package.json） */
  version: string
  /** 窗口没有系统标题栏（Windows / Linux）：界面自己画最小化 / 最大化 / 关闭按钮，并在顶部留出可拖动的区域 */
  frameless: boolean
  /** 托盘图标创建成功：关闭窗口只是收进托盘，程序继续在后台运行，要从托盘右键菜单退出。false 时关闭就是退出 */
  tray: boolean
  /** 网关端口（默认 8765；环境变量 WXHOOK_CLIENT_PORT 可改）。界面按它拼接口地址 */
  serverPort: number
  /** 环境变量 WXHOOK_CLIENT_NO_SPAWN=1：只做检测，不启动也不结束任何进程（联调验收时用） */
  spawnDisabled: boolean
  dev: boolean
  versions: { electron: string; chrome: string; node: string }
}

/** 推给渲染层的进程事件：每次都带最新状态快照 */
export interface ProcsPush {
  status: ProcsSnapshot
  event?: ConnectorEvent
}
