import { type ChildProcess, execFile, spawn } from 'node:child_process'
import { EventEmitter } from 'node:events'
import http from 'node:http'
import net from 'node:net'
import { StringDecoder } from 'node:string_decoder'
import { describeEvent, parseConnectorLine, splitLines } from '../shared/connector'
import type { ConnectorEvent, ProcName, ProcStatus, ProcsPush, ProcsSnapshot } from '../shared/types'

export interface ProcOptions {
  /** 项目根目录（wxhook/ 和 research/ 所在的那一级），子进程的工作目录。打包模式下不使用 */
  root: string
  /** 项目虚拟环境里的 Python。打包模式下不使用 */
  python: string
  /** 打包版两个 exe（wxhook-server.exe / wxhook-gateway.exe）。给了就不再用 python，见 app.ts 的 findToolDir */
  tool?: { server: string; gateway: string } | null
  /** 打包模式的数据目录（客户端 exe 所在目录，logs/ 落在这里）：子进程的工作目录，并以 WXHOOK_APP_DIR 传入 */
  appDir?: string | null
  /** 用户手选的微信安装目录，以 WXHOOK_EXE 传给两个子进程 */
  weixinDir?: string
  /** 网关监听的端口（默认 8765） */
  serverPort: number
  /** 只做检测，不启动也不结束任何进程（环境变量 WXHOOK_CLIENT_NO_SPAWN=1） */
  spawnDisabled: boolean
}

/** 打包版连接器的进程镜像名。findConnectorPids 和 killableListeners 都认它。 */
export const PACKAGED_CONNECTOR_IMAGE = 'wxhook-gateway.exe'
/** 打包版网关的进程镜像名。端口上监听的是它时也可以安全结束（它就是我们的服务）。 */
export const PACKAGED_SERVER_IMAGE = 'wxhook-server.exe'

const SERVER_READY_TIMEOUT = 30000
const ATTACH_TIMEOUT = 60000
const TAIL_LINES = 30

function idle(name: ProcName): ProcStatus {
  return { name, state: 'stopped', owned: false, detail: '' }
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

async function until(done: () => boolean | Promise<boolean>, timeoutMs: number, intervalMs = 300): Promise<boolean> {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (await done()) return true
    await sleep(intervalMs)
  }
  return done()
}

/**
 * 结束一个进程及其所有子进程。Windows 上必须带 /T：虚拟环境里的 python.exe 只是跳板，
 * 真正的解释器是它的子进程，只结束跳板会留下孤儿进程继续占着端口或 hook。
 */
export function killTree(pid: number): Promise<void> {
  return new Promise((resolve) => {
    if (process.platform === 'win32') {
      execFile('taskkill', ['/F', '/T', '/PID', String(pid)], { windowsHide: true, timeout: 10000 }, () => resolve())
      return
    }
    try {
      process.kill(-pid, 'SIGTERM') // 子进程以 detached 启动，自成进程组
    } catch {
      try {
        process.kill(pid, 'SIGTERM')
      } catch {
        // 进程已经不在了
      }
    }
    resolve()
  })
}

/**
 * 连接器进程的两种形态：源码运行（命令行含 research/gateway.py 或 research\gateway.py）和
 * 打包运行（进程镜像 wxhook-gateway.exe）。PowerShell 的 -match 和 pgrep -f 都按正则匹配，
 * 这里只用两者都支持的写法。
 */
export const CONNECTOR_PATTERN = 'research[/\\\\]+gateway\\.py'

/**
 * 正在运行的连接器（research/gateway.py）的 PID 列表；虚拟环境的跳板和真正的解释器各算一个。
 * 跑 tests/test_gateway.py 之类的不算。查不到（系统命令不可用）时返回空列表。
 */
export function findConnectorPids(): Promise<number[]> {
  return new Promise((resolve) => {
    const done = (output: string): void => {
      const pids = output
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter((s) => /^\d+$/.test(s))
        .map(Number)
      resolve(Array.from(new Set(pids)))
    }
    if (process.platform === 'win32') {
      const script =
        "Get-CimInstance Win32_Process | " +
        `Where-Object { $_.Name -eq '${PACKAGED_CONNECTOR_IMAGE}' -or ` +
        "(($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -match '" +
        CONNECTOR_PATTERN +
        "') } | ForEach-Object { $_.ProcessId }"
      execFile(
        'powershell.exe',
        ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', script],
        { windowsHide: true, timeout: 20000, encoding: 'utf8' },
        (err, stdout) => done(err ? '' : stdout)
      )
      return
    }
    execFile('pgrep', ['-f', CONNECTOR_PATTERN], { encoding: 'utf8' }, (err, stdout) => done(err ? '' : stdout))
  })
}

/** 端口上是否有 wxhook 服务（GET /api/status 返回 200）。 */
export function serverReachable(port: number, timeoutMs = 1500): Promise<boolean> {
  return new Promise((resolve) => {
    const req = http.get(`http://127.0.0.1:${port}/api/status`, { timeout: timeoutMs }, (res) => {
      res.resume()
      resolve(res.statusCode === 200)
    })
    req.on('timeout', () => {
      req.destroy()
      resolve(false)
    })
    req.on('error', () => resolve(false))
  })
}

/** 客户端用到的接口。端口上的服务缺任何一条，或没开放给界面的跨来源访问，都按"旧版本"处理。 */
export const REQUIRED_PATHS = [
  '/api/status',
  '/api/messages/recent',
  '/api/autoreply/settings',
  '/api/autoreply/keywords',
  '/api/autoreply/ai',
  '/api/schedule/tasks',
  '/api/settings'
]

export interface ServerProbe {
  /** 端口上有能应答的 wxhook 服务 */
  reachable: boolean
  /** 是客户端需要的版本：接口齐全，并且允许界面所在的来源访问 */
  current: boolean
  /** 不是当前版本的原因 */
  detail: string
}

/**
 * 按 /openapi.json 的内容和跨来源响应头判断端口上的服务能不能用。纯函数，便于测试。
 * 接口齐全但没开放给界面来源的也算不能用：界面进了主界面也读不到任何数据。
 */
export function judgeOpenApi(body: unknown, allowOrigin: string | null, origin: string): { current: boolean; detail: string } {
  const paths = (body as { paths?: unknown } | null)?.paths
  if (!paths || typeof paths !== 'object' || Array.isArray(paths)) return { current: false, detail: '接口清单读不懂' }
  const missing = REQUIRED_PATHS.filter((path) => !(path in (paths as Record<string, unknown>)))
  if (missing.length) return { current: false, detail: `缺少接口 ${missing.join('、')}` }
  if (allowOrigin !== '*' && allowOrigin !== origin) return { current: false, detail: '没有开放给界面的跨来源访问' }
  return { current: true, detail: '' }
}

async function fetchOpenApi(
  port: number,
  origin: string,
  timeoutMs: number
): Promise<{ json: unknown; allowOrigin: string | null } | null> {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/openapi.json`, {
      headers: { Origin: origin },
      signal: AbortSignal.timeout(timeoutMs)
    })
    if (!res.ok) return null
    return { json: await res.json(), allowOrigin: res.headers.get('access-control-allow-origin') }
  } catch {
    return null
  }
}

/** 探测端口上的服务：有没有、是不是客户端需要的版本。origin 是界面所在的来源（打包后 app://wxhook）。 */
export async function probeServer(port: number, origin: string, timeoutMs = 1500): Promise<ServerProbe> {
  const openapi = await fetchOpenApi(port, origin, timeoutMs)
  if (!openapi) {
    // 读不到接口清单：/api/status 能应答说明是个更老的版本，否则认为没有服务
    return (await serverReachable(port, timeoutMs))
      ? { reachable: true, current: false, detail: '读不到接口清单' }
      : { reachable: false, current: false, detail: '' }
  }
  return { reachable: true, ...judgeOpenApi(openapi.json, openapi.allowOrigin, origin) }
}

/** netstat -ano 的输出里，监听在 port 上的进程 PID（去重）。纯函数，便于测试。 */
export function parseListenPids(output: string, port: number): number[] {
  const pids: number[] = []
  for (const line of output.split(/\r?\n/)) {
    // 协议  本地地址  外部地址  状态  PID
    const cols = line.trim().split(/\s+/)
    if (cols.length < 5 || !cols[1].endsWith(`:${port}`) || cols[3] !== 'LISTENING' || !/^\d+$/.test(cols[4])) continue
    pids.push(Number(cols[4]))
  }
  return Array.from(new Set(pids))
}

function parsePids(output: string): number[] {
  const pids = output
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter((s) => /^\d+$/.test(s))
    .map(Number)
  return Array.from(new Set(pids))
}

/** 监听在某个端口上的进程 PID。查不到（系统命令不可用）时返回空列表。 */
export function listenPids(port: number): Promise<number[]> {
  return new Promise((resolve) => {
    if (process.platform === 'win32') {
      execFile('netstat', ['-ano', '-p', 'tcp'], { windowsHide: true, timeout: 15000, encoding: 'utf8' }, (err, stdout) =>
        resolve(err ? [] : parseListenPids(stdout, port))
      )
      return
    }
    execFile('lsof', ['-ti', `tcp:${port}`, '-sTCP:LISTEN'], { encoding: 'utf8' }, (err, stdout) => resolve(err ? [] : parsePids(stdout)))
  })
}

/** 进程镜像名（python.exe 等）。Windows 以外或查不到时为 null。 */
async function processImage(pid: number): Promise<string | null> {
  if (process.platform !== 'win32') return null
  return new Promise((resolve) => {
    execFile('tasklist', ['/FI', `PID eq ${pid}`, '/FO', 'CSV', '/NH'], { windowsHide: true, timeout: 10000, encoding: 'utf8' }, (err, stdout) => {
      const line = stdout.split(/\r?\n/).find((s) => s.startsWith('"'))
      resolve(err || !line ? null : (line.split('","')[0]?.replace(/^"/, '') ?? null))
    })
  })
}

/**
 * 能不能结束监听在端口上的这些进程：必须都确认是我们的服务（源码运行的 python.exe / pythonw.exe，
 * 或打包版的 wxhook-server.exe）。端口上是别的程序时不能误杀，返回 false 和原因。Windows 以外不检查进程名。
 */
async function killableListeners(port: number, pids: number[]): Promise<{ ok: boolean; reason: string }> {
  if (!pids.length) return { ok: false, reason: `端口 ${port} 上没有找到可结束的服务进程，请手动结束旧版本的网关后重试` }
  if (process.platform !== 'win32') return { ok: true, reason: '' }
  const images = await Promise.all(pids.map((pid) => processImage(pid)))
  const ours = (image: string | null): boolean => image !== null && (/^pythonw?\.exe$/i.test(image) || new RegExp(`^${PACKAGED_SERVER_IMAGE.replace('.', '\\.')}$`, 'i').test(image))
  const others = images.filter((image) => image !== null && !ours(image))
  if (others.length) return { ok: false, reason: `端口 ${port} 被其它程序占用（${others.join('、')}），请手动处理后重试` }
  if (images.includes(null)) return { ok: false, reason: `没能确认端口 ${port} 上的服务进程，请手动结束旧版本的网关后重试` }
  return { ok: true, reason: '' }
}

/** 端口是否被占用（不关心占用者是谁）。 */
export function portInUse(port: number, timeoutMs = 800): Promise<boolean> {
  return new Promise((resolve) => {
    const socket = net.connect({ port, host: '127.0.0.1' })
    const finish = (result: boolean): void => {
      socket.destroy()
      resolve(result)
    }
    socket.setTimeout(timeoutMs)
    socket.once('connect', () => finish(true))
    socket.once('timeout', () => finish(false))
    socket.once('error', () => finish(false))
  })
}

/** 连接器的启动参数：auto 自动找微信主进程，0 表示一直运行；noRestart 对应 --no-restart。 */
export function connectorArgs(noRestart: boolean): string[] {
  return ['research/gateway.py', 'auto', '0', ...(noRestart ? ['--no-restart'] : [])]
}

/**
 * 连接器（research/gateway.py）和网关（wxhook.server）两个子进程的启动、复用、停止。
 *
 * 两条硬规则：
 *  - 已经有连接器在跑就绝不再起一份——两份 hook 同时注入会让微信崩溃；端口上已经有网关服务也直接复用。
 *  - 退出客户端时只结束自己启动的进程，别人手动启动的不动。唯一的例外是 replaceServer：端口上是旧版本的网关、
 *    用户在界面上确认后，才结束它并由客户端重新启动。
 */
export class ProcManager {
  private readonly emitter = new EventEmitter()
  private readonly children = new Map<ProcName, ChildProcess>()
  private readonly stopping = new Set<ProcName>()
  private readonly tails: Record<ProcName, string[]> = { connector: [], server: [] }
  private statuses: Record<ProcName, ProcStatus>

  constructor(readonly opts: ProcOptions) {
    this.statuses = { connector: idle('connector'), server: idle('server') }
  }

  /** 界面所在的来源：开发时是 Vite 的地址，打包后是 app://wxhook。探测网关时按它检查跨来源访问。 */
  private rendererOrigin(): string {
    return process.env.ELECTRON_RENDERER_URL ?? 'app://wxhook'
  }

  onPush(listener: (payload: ProcsPush) => void): () => void {
    this.emitter.on('push', listener)
    return () => {
      this.emitter.off('push', listener)
    }
  }

  snapshot(): ProcsSnapshot {
    return { connector: { ...this.statuses.connector }, server: { ...this.statuses.server } }
  }

  /** 用户手选了新的微信安装目录：之后启动的子进程都用它（以 WXHOOK_EXE 传入）。 */
  setWeixinDir(dir: string | undefined): void {
    this.opts.weixinDir = dir
  }

  private update(name: ProcName, patch: Partial<ProcStatus>, event?: ConnectorEvent): void {
    const next: ProcStatus = { ...this.statuses[name], ...patch, name }
    if (next.state !== 'failed') delete next.reason // reason 只说明"为什么失败"，状态一变就清掉
    this.statuses[name] = next
    this.emitter.emit('push', { status: this.snapshot(), event })
  }

  private baseUrl(): string {
    return `http://127.0.0.1:${this.opts.serverPort}`
  }

  private childEnv(): NodeJS.ProcessEnv {
    return {
      ...process.env,
      PYTHONUTF8: '1', // 微信路径等可能是中文，统一 UTF-8 输出
      WXHOOK_PORT: String(this.opts.serverPort),
      // 打包模式：数据目录（logs/）由客户端指定（便携版 = 客户端 exe 所在目录）
      ...(this.opts.appDir ? { WXHOOK_APP_DIR: this.opts.appDir } : {}),
      ...(this.opts.weixinDir ? { WXHOOK_EXE: this.opts.weixinDir } : {})
    }
  }

  private pushTail(name: ProcName, line: string): void {
    const tail = this.tails[name]
    if (line.trim()) tail.push(line)
    while (tail.length > TAIL_LINES) tail.shift()
  }

  private tailText(name: ProcName): string {
    return this.tails[name].slice(-3).join(' | ')
  }

  /**
   * 端口上已经有服务时处理复用：版本对就复用并返回 true；是旧版本就记为失败（reason=outdated，
   * 界面据此引导用户结束它）。端口上没有服务返回 false。
   */
  private async reuseExisting(): Promise<boolean> {
    const name: ProcName = 'server'
    const probe = await probeServer(this.opts.serverPort, this.rendererOrigin())
    if (!probe.reachable) return false
    if (probe.current) {
      this.update(name, { state: 'reused', owned: false, detail: `${this.baseUrl()} 已有服务，直接复用`, exitCode: undefined })
    } else {
      this.update(name, {
        state: 'failed',
        owned: false,
        reason: 'outdated',
        detail: `${this.baseUrl()} 上运行的是旧版本的网关服务（${probe.detail}），界面需要的功能用不了。请结束它，由客户端重新启动新版本。`,
        exitCode: undefined
      })
    }
    return true
  }

  /** 探测两个进程是不是已经在运行（启动界面、"重新检测"用）。不动任何进程。 */
  async detect(): Promise<ProcsSnapshot> {
    if (!this.children.has('connector')) {
      const running = await findConnectorPids()
      if (running.length) {
        this.update('connector', {
          state: 'reused',
          owned: false,
          detail: `已在运行（PID ${running.join('、')}），直接复用`,
          exitCode: undefined
        })
      } else if (this.statuses.connector.state === 'reused') {
        this.update('connector', idle('connector'))
      }
    }
    if (!this.children.has('server') && this.statuses.server.state !== 'starting') {
      if (!(await this.reuseExisting()) && this.statuses.server.state === 'reused') {
        this.update('server', idle('server'))
      }
    }
    return this.snapshot()
  }

  /** 启动网关（wxhook.server）。端口上已经有服务就复用，不重复启动。等到接口就绪（或失败）才返回。 */
  async startServer(): Promise<ProcStatus> {
    const name: ProcName = 'server'
    if (this.children.has(name)) return { ...this.statuses[name] }
    if (await this.reuseExisting()) return { ...this.statuses[name] }
    if (this.opts.spawnDisabled) {
      this.update(name, { ...idle(name), detail: '已禁用启动（WXHOOK_CLIENT_NO_SPAWN）' })
      return { ...this.statuses[name] }
    }
    if (await portInUse(this.opts.serverPort)) {
      this.update(name, { state: 'failed', owned: false, detail: `端口 ${this.opts.serverPort} 已被其它程序占用` })
      return { ...this.statuses[name] }
    }
    this.update(name, { state: 'starting', owned: true, detail: '正在启动…', exitCode: undefined })
    this.watch(name, this.spawnProc(name, this.opts.tool ? [] : ['-m', 'wxhook.server'], (line) => this.pushTail(name, line)))
    const ready = await until(() => serverReachable(this.opts.serverPort), SERVER_READY_TIMEOUT)
    if (ready && this.children.has(name)) {
      this.update(name, { state: 'running', detail: `运行中 · ${this.baseUrl()}` })
      return { ...this.statuses[name] }
    }
    if (!this.children.has(name)) return { ...this.statuses[name] } // 启动途中就退出了：exit 回调已写明原因
    this.update(name, { state: 'failed', detail: `${SERVER_READY_TIMEOUT / 1000} 秒内没有在 ${this.baseUrl()} 就绪：${this.tailText(name)}` })
    this.stopping.add(name)
    await this.killChild(name)
    return { ...this.statuses[name] }
  }

  /**
   * 端口上是旧版本的网关时，用户在界面确认后调用：结束它，改由客户端启动新版本。
   * 只结束监听端口的 Python 进程，连接器和微信不碰；端口上是别的程序时不结束，按被占用处理。
   */
  async replaceServer(): Promise<ProcStatus> {
    const name: ProcName = 'server'
    const port = this.opts.serverPort
    if (this.children.has(name)) {
      await this.stop(name)
    } else if (!this.opts.spawnDisabled) {
      const pids = (await listenPids(port)).filter((pid) => pid !== process.pid)
      const check = await killableListeners(port, pids)
      if (!check.ok) {
        this.update(name, { state: 'failed', owned: false, reason: 'outdated', detail: check.reason })
        return { ...this.statuses[name] }
      }
      this.update(name, { state: 'starting', owned: false, detail: `正在结束旧版本的服务（PID ${pids.join('、')}）…` })
      for (const pid of pids) await killTree(pid)
      await until(async () => !(await portInUse(port)), 8000)
    }
    return this.startServer()
  }

  /**
   * 启动连接器。已经在跑的连接器直接复用——这里再查一次是硬保护，不依赖调用方先判断。
   * noRestart=true：没有可用密钥时不重启微信，连接器打印 NEED_KEY 后以退出码 3 结束，由界面征得用户同意。
   * 返回时连接器要么已附加到微信，要么已经退出 / 失败。
   */
  async startConnector(options: { noRestart: boolean }): Promise<ProcStatus> {
    const name: ProcName = 'connector'
    if (this.children.has(name)) return { ...this.statuses[name] }
    const running = await findConnectorPids()
    if (running.length) {
      this.update(name, { state: 'reused', owned: false, detail: `已在运行（PID ${running.join('、')}），直接复用`, exitCode: undefined })
      return { ...this.statuses[name] }
    }
    if (this.opts.spawnDisabled) {
      this.update(name, { ...idle(name), detail: '已禁用启动（WXHOOK_CLIENT_NO_SPAWN）' })
      return { ...this.statuses[name] }
    }
    this.tails[name] = []
    this.update(
      name,
      { state: 'starting', owned: true, exitCode: undefined },
      { type: 'log', text: options.noRestart ? '正在启动连接器…' : '正在启动连接器（将重启微信以捕获密钥）…' }
    )
    // 打包版：wxhook-gateway.exe 的参数从 'auto' 开始（不再有脚本路径前缀）
    const args = this.opts.tool ? connectorArgs(options.noRestart).slice(1) : connectorArgs(options.noRestart)
    this.watch(name, this.spawnProc(name, args, (line) => this.onConnectorLine(line)))
    const attached = await until(() => this.statuses[name].state !== 'starting', ATTACH_TIMEOUT)
    if (!attached && this.children.has(name)) {
      // 60 秒还没附加：多半是微信没起来，停掉免得挂着一个半成品连接器
      this.update(name, { state: 'failed', detail: `60 秒内没有附加到微信：${this.tailText(name)}` })
      this.stopping.add(name)
      await this.killChild(name)
    }
    return { ...this.statuses[name] }
  }

  /** 用户同意重启微信后调用：停掉现有连接器（包括不是本客户端启动的），再不带 --no-restart 重新启动。 */
  async captureKeys(): Promise<ProcStatus> {
    if (this.opts.spawnDisabled) return this.startConnector({ noRestart: false })
    await this.stop('connector', { includeReused: true })
    return this.startConnector({ noRestart: false })
  }

  /** 停止一个进程。includeReused：连不是本客户端启动的连接器也结束（只在用户明确要重启微信时用）。 */
  async stop(name: ProcName, options: { includeReused?: boolean } = {}): Promise<void> {
    if (this.children.has(name)) {
      this.stopping.add(name)
      this.update(name, { detail: '正在停止…' })
      await this.killChild(name)
    }
    if (name === 'connector' && options.includeReused && !this.opts.spawnDisabled) {
      for (const pid of await findConnectorPids()) await killTree(pid)
      await until(async () => (await findConnectorPids()).length === 0, 8000)
    }
    if (!this.children.has(name) && this.statuses[name].state !== 'failed') {
      this.update(name, idle(name))
    }
  }

  /** 客户端退出前调用：只结束自己启动的进程。 */
  async stopOwned(): Promise<void> {
    for (const name of ['connector', 'server'] as ProcName[]) {
      if (!this.children.has(name)) continue
      this.stopping.add(name)
      await this.killChild(name)
    }
  }

  // ---- 内部 ----

  private spawnProc(name: ProcName, args: string[], onLine: (line: string) => void): ChildProcess {
    // 打包模式：直接跑 resources/bin 下的 exe；开发模式：venv 的 python 跑源码
    const cmd = this.opts.tool ? (name === 'server' ? this.opts.tool.server : this.opts.tool.gateway) : this.opts.python
    const child = spawn(cmd, args, {
      cwd: this.opts.tool ? this.opts.appDir ?? process.cwd() : this.opts.root,
      env: this.childEnv(),
      windowsHide: true,
      detached: process.platform !== 'win32',
      stdio: ['ignore', 'pipe', 'pipe']
    })
    // 按字节收、按行切：中文可能被拆在两个数据块里，半行要留到下一块再拼
    const attach = (stream: NodeJS.ReadableStream | null): void => {
      if (!stream) return
      const decoder = new StringDecoder('utf8')
      let rest = ''
      stream.on('data', (chunk: Buffer) => {
        const { lines, rest: leftover } = splitLines(rest + decoder.write(chunk))
        rest = leftover
        for (const line of lines) onLine(line)
      })
    }
    attach(child.stdout)
    attach(child.stderr)
    return child
  }

  /** 登记子进程并在它退出时更新状态。 */
  private watch(name: ProcName, child: ChildProcess): ChildProcess {
    this.children.set(name, child)
    child.once('error', (e) => {
      this.children.delete(name)
      this.update(name, { state: 'failed', detail: `无法启动：${e.message}` })
    })
    child.once('exit', (code) => {
      this.children.delete(name)
      if (this.statuses[name].state === 'failed') {
        this.update(name, { exitCode: code })
        return
      }
      const intentional = this.stopping.delete(name)
      const needKey = name === 'connector' && code === 3
      const state: ProcStatus['state'] = intentional ? 'stopped' : 'exited'
      this.update(
        name,
        {
          state,
          exitCode: code,
          detail: intentional
            ? '已停止'
            : needKey
              ? '没有可用的解密密钥：需要重启微信重新登录来捕获'
              : `已退出（退出码 ${code ?? '?'}）${this.tailText(name) ? `：${this.tailText(name)}` : ''}`
        },
        name === 'connector' ? { type: 'exited', code } : undefined
      )
    })
    return child
  }

  private async killChild(name: ProcName): Promise<void> {
    const child = this.children.get(name)
    if (!child) return
    const exited = new Promise<void>((resolve) => child.once('exit', () => resolve()))
    if (child.pid) await killTree(child.pid)
    await Promise.race([exited, sleep(8000)])
    this.children.delete(name)
  }

  /** 连接器的一行输出：解析成事件，顺便把状态说明更新成最新进度。密钥本身在这里就被打码了。 */
  private onConnectorLine(line: string): void {
    const event = parseConnectorLine(line)
    if (!event) return
    this.pushTail('connector', describeEvent(event) ?? line)
    const name: ProcName = 'connector'
    let detail: string | undefined
    switch (event.type) {
      case 'step':
        if (event.step === 'launched') detail = `微信已重新启动（PID ${event.pid}），正在附加…`
        else if (event.step === 'waiting-login') detail = '等待微信登录…'
        else if (event.step === 'login') detail = event.ok ? '已登录' : '还没检测到登录，继续等待'
        else detail = '微信已关闭，正在重新启动…'
        break
      case 'attached':
        this.update(name, { state: 'running', pid: event.pid, detail: `运行中 · 已附加 PID ${event.pid} · 密钥 ${event.solved}/${event.total}` }, event)
        return
      case 'progress':
        detail = `运行中 · 已捕获 ${event.solved}/${event.total}`
        break
      case 'need-key':
        detail = `没有可用的解密密钥（0/${event.total}）`
        break
      case 'detached':
        detail = `微信已退出（${event.reason}）`
        break
      default:
        // log / key / ready：不改状态说明，只把事件转给界面
        this.update(name, {}, event)
        return
    }
    this.update(name, { detail }, event)
  }
}
