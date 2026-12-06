import { spawn, type ChildProcess } from 'node:child_process'
import type { EnvCheck } from '../shared/types'
import { killTree } from './procs'

function internal(message: string): EnvCheck {
  return {
    ok: false,
    error: 'internal',
    message,
    exe: null,
    install_root: null,
    version: null,
    version_dirs: [],
    supported_version: '',
    version_ok: false,
    version_message: null,
    dll_sha256_match: null,
    weixin_pid: null,
    updater: [],
    storage_root: null,
    storage_error: null,
    wxid: '',
    keys: { solved: 0, total: 0 },
    download_url: ''
  }
}

/**
 * 运行环境检测并解析结果。两种方式：打包版直接跑 wxhook-envcheck.exe，开发模式用
 * python -m wxhook.envcheck。任何失败（起不来、超时、输出不是 JSON）都变成 error=internal
 * 的检测结果，不抛异常——检测本身出错也要让界面能显示原因。
 */
export function runEnvCheck(
  opts: { root: string | null; python: string | null; tool: string | null; appDir: string | null },
  exe: string | null | undefined,
  timeoutMs = 60000
): Promise<EnvCheck> {
  return new Promise((resolvePromise) => {
    const args = opts.tool
      ? ['--json', ...(exe ? ['--exe', exe] : [])]
      : ['-m', 'wxhook.envcheck', '--json', ...(exe ? ['--exe', exe] : [])]
    const cmd = opts.tool ?? opts.python ?? 'python'
    let child: ChildProcess
    try {
      child = spawn(cmd, args, {
        cwd: opts.tool ? opts.appDir ?? process.cwd() : opts.root ?? process.cwd(),
        env: { ...process.env, PYTHONUTF8: '1' },
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe']
      })
    } catch (e) {
      resolvePromise(internal(`无法启动环境检测：${(e as Error).message}`))
      return
    }
    const stdout: Buffer[] = []
    const stderr: Buffer[] = []
    let settled = false
    const settle = (result: EnvCheck): void => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolvePromise(result)
    }
    const timer = setTimeout(() => {
      const pid = child.pid
      if (pid) void killTree(pid)
      settle(internal('环境检测超过 60 秒没有返回，已终止'))
    }, timeoutMs)
    child.stdout?.on('data', (chunk: Buffer) => stdout.push(chunk))
    child.stderr?.on('data', (chunk: Buffer) => stderr.push(chunk))
    child.once('error', (e) => settle(internal(`无法运行环境检测（${cmd}）：${e.message}`)))
    child.once('close', (code) => {
      const text = Buffer.concat(stdout).toString('utf8')
      const lastLine = text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean).pop() ?? ''
      try {
        const parsed: unknown = JSON.parse(lastLine)
        if (parsed && typeof parsed === 'object' && 'ok' in parsed) {
          settle(parsed as EnvCheck)
          return
        }
      } catch {
        // 输出不是 JSON：按下面统一报错
      }
      const errText = Buffer.concat(stderr).toString('utf8').trim().split(/\r?\n/).slice(-3).join(' ')
      settle(internal(`环境检测没有返回结果（退出码 ${code ?? '?'}）${errText ? `：${errText}` : ''}`))
    })
  })
}
