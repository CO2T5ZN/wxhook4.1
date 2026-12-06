import type { CaptureStep, ConnectorEvent } from './types'

const HEX64 = /\b[0-9a-fA-F]{64}\b/g
const STEP_NAMES: CaptureStep[] = ['closed', 'launched', 'waiting-login', 'login']

/**
 * 连接器（research/gateway.py）的一行输出 → 事件。
 * 认不出的行归为 log；其中的 64 位十六进制（数据库密钥）一律打码，不往界面送。
 */
export function parseConnectorLine(line: string): ConnectorEvent | null {
  const text = line.trim()
  if (!text) return null
  let m: RegExpMatchArray | null
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] STEP (\S+)(?: pid=(\d+))?(?: ok=(\S+))?/))) {
    const step = m[1] as CaptureStep
    if (!STEP_NAMES.includes(step)) return { type: 'log', text }
    return {
      type: 'step',
      step,
      pid: m[2] ? Number(m[2]) : undefined,
      ok: m[3] === undefined ? undefined : m[3] === 'True'
    }
  }
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] NEED_KEY wxid=\S* solved=(\d+)\/(\d+)/))) {
    return { type: 'need-key', solved: Number(m[1]), total: Number(m[2]) }
  }
  if ((m = text.match(/^attached pid=(\d+) storage=.* keys=(\d+)\/(\d+)/))) {
    return { type: 'attached', pid: Number(m[1]), solved: Number(m[2]), total: Number(m[3]) }
  }
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] KEY (\S+)\s/))) {
    return { type: 'key', db: m[1] }
  }
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] SOLVED (\d+)\/(\d+)/))) {
    return { type: 'progress', solved: Number(m[1]), total: Number(m[2]) }
  }
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] traces=\d+ keys=\d+ solved=(\d+)\/(\d+)/))) {
    return { type: 'progress', solved: Number(m[1]), total: Number(m[2]) }
  }
  if ((m = text.match(/^\[\d{2}:\d{2}:\d{2}\] DETACHED reason=(\S+) crash=(.*)$/))) {
    return { type: 'detached', reason: m[1], crash: m[2] }
  }
  if (/^loaded; waiting for hooks/.test(text)) return { type: 'ready' }
  return { type: 'log', text: text.replace(HEX64, '〈密钥已打码〉') }
}

/**
 * 把字节流按行切开（一个块里可能有半行、多行）。返回 { lines, rest }：lines 不带换行符，rest 是还没结束的半行。
 */
export function splitLines(buffer: string): { lines: string[]; rest: string } {
  const parts = buffer.split(/\r?\n/)
  const rest = parts.pop() ?? ''
  return { lines: parts, rest }
}

/** 事件在界面的实时日志里显示成一行（给 key / progress 类事件补上可读文字）。 */
export function describeEvent(event: ConnectorEvent): string | null {
  switch (event.type) {
    case 'log':
      return event.text
    case 'step':
      if (event.step === 'closed') return '微信已关闭'
      if (event.step === 'launched') return `微信已重新启动（PID ${event.pid}）`
      if (event.step === 'waiting-login') return '等待登录，请在微信窗口完成登录'
      return event.ok ? '已检测到登录' : '90 秒内没有检测到登录，连接器继续等待'
    case 'attached':
      return `连接器已附加到微信（PID ${event.pid}），已缓存密钥 ${event.solved}/${event.total}`
    case 'key':
      return `KEY ${event.db}`
    case 'progress':
      return `已解出 ${event.solved}/${event.total}`
    case 'need-key':
      return `没有可用的解密密钥（0/${event.total}）`
    case 'ready':
      return '注入完成，等待消息'
    case 'detached':
      return `微信已退出（${event.reason}）`
    case 'exited':
      return event.code === null ? '连接器已结束' : `连接器已结束（退出码 ${event.code}）`
  }
}
