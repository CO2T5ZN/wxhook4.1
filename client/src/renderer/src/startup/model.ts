/**
 * 启动流程的纯逻辑：环境检测五项怎么显示、密钥捕获的步骤怎么随连接器输出推进。
 * 不依赖 Vue 和 DOM，方便单元测试。
 */
import type { ConnectorEvent, EnvCheck } from '@shared/types'
import { describeEvent } from '@shared/connector'

export type RowState = 'ok' | 'err' | 'busy' | 'skip'
export interface EnvRow {
  key: 'dir' | 'version' | 'process' | 'updater' | 'data'
  title: string
  state: RowState
  sub: string
  /** 文字用错误色强调 */
  bad?: boolean
}

const TITLES: Record<EnvRow['key'], string> = {
  dir: '微信安装目录',
  version: '微信版本',
  process: '微信进程',
  updater: '微信升级器',
  data: '微信数据目录'
}

/** 环境检测的五项。env 为 null 表示还在检测（全部转圈）。 */
export function envRows(env: EnvCheck | null): EnvRow[] {
  const keys = Object.keys(TITLES) as EnvRow['key'][]
  if (!env) return keys.map((key) => ({ key, title: TITLES[key], state: 'busy', sub: '' }))

  const found = Boolean(env.exe)
  const mismatch = found && !env.version_ok
  const rows: EnvRow[] = [
    {
      key: 'dir',
      title: TITLES.dir,
      state: found ? 'ok' : 'err',
      sub: env.exe ? (env.install_root || env.exe) : '未检测到',
      bad: !found
    },
    {
      key: 'version',
      title: TITLES.version,
      state: mismatch ? 'err' : env.version_ok ? 'ok' : 'skip',
      sub: env.version_message || (found ? '未能识别' : '没有安装目录，无法判断'),
      bad: mismatch
    }
  ]
  // 没找到安装目录或版本不符：后面三项没有意义，按原型不检查
  if (!found || mismatch) {
    const why = found ? '版本不符，未检查' : '没有安装目录，未检查'
    rows.push(
      { key: 'process', title: TITLES.process, state: 'skip', sub: why },
      { key: 'updater', title: TITLES.updater, state: 'skip', sub: why },
      { key: 'data', title: TITLES.data, state: 'skip', sub: why }
    )
    return rows
  }
  rows.push({
    key: 'process',
    title: TITLES.process,
    state: 'ok',
    sub: env.weixin_pid ? `运行中，主进程 PID ${env.weixin_pid}` : '未运行（连接器会自动拉起）'
  })
  const updater = env.updater.join('；')
  rows.push({
    key: 'updater',
    title: TITLES.updater,
    state: updater ? 'ok' : 'skip',
    sub: updater
      ? env.updater.some((line) => /blocked|disabled/i.test(line))
        ? '已禁用，不会被自动升级'
        : updater
      : '未检查'
  })
  const cached = env.keys.total > 0 ? `（已缓存密钥 ${env.keys.solved}/${env.keys.total}）` : ''
  rows.push({
    key: 'data',
    title: TITLES.data,
    state: env.storage_error ? 'skip' : env.storage_root ? 'ok' : 'skip',
    sub: env.storage_error ? env.storage_error : env.storage_root ? `已定位${cached}` : '未检查'
  })
  return rows
}

// ---- 密钥捕获 ----

export type StepState = 'pending' | 'active' | 'done' | 'failed'
export interface LogLine {
  time: string
  text: string
  tone: 'ok' | 'bad' | ''
}
export interface CaptureState {
  steps: { state: StepState; note: string }[]
  solved: number
  total: number
  seenKey: boolean
  /** 最后一次进度更新的时刻（毫秒），还没有过进度时为 0 */
  lastProgressAt: number
  /** 已判定捕获结束 */
  settled: boolean
  /** 失败原因；空串表示没有失败 */
  failed: string
  log: LogLine[]
}

export const CAPTURE_TITLES = ['关闭微信', '重新启动微信', '等待微信登录', '捕获解密密钥', '解密验证']
/** 最后一个密钥之后安静这么久，就认为捕获结束（本机就有 21/22 一直解不出的库，不能等全部解出） */
export const CAPTURE_QUIET_MS = 6000
const MAX_LOG = 200

export function initialCapture(): CaptureState {
  return {
    steps: CAPTURE_TITLES.map((_) => ({ state: 'pending', note: '' })),
    solved: 0,
    total: 0,
    seenKey: false,
    lastProgressAt: 0,
    settled: false,
    failed: '',
    log: []
  }
}

type Steps = CaptureState['steps']

function withStep(steps: Steps, index: number, patch: Partial<Steps[number]>): Steps {
  const next = steps.slice()
  next[index] = { ...next[index], ...patch }
  return next
}

/** 把当前进行中的那一步标成失败（微信退出、连接器结束）。 */
function failActive(steps: Steps): Steps {
  return steps.map((step) => (step.state === 'active' ? { ...step, state: 'failed' as const } : step))
}

function withLog(state: CaptureState, event: ConnectorEvent, clock: string): LogLine[] {
  const text = describeEvent(event)
  if (!text) return state.log
  const tone: LogLine['tone'] =
    event.type === 'key' || (event.type === 'step' && event.step === 'login' && event.ok === true)
      ? 'ok'
      : event.type === 'detached' || (event.type === 'step' && event.step === 'login' && event.ok === false)
        ? 'bad'
        : ''
  return [...state.log, { time: clock, text, tone }].slice(-MAX_LOG)
}

/** 连接器的一条输出 → 推进捕获步骤。返回新状态，不改动传入的对象。 */
export function applyCaptureEvent(state: CaptureState, event: ConnectorEvent, now: number, clock: string): CaptureState {
  const log = withLog(state, event, clock)
  let { steps, solved, total, seenKey, lastProgressAt, failed } = state
  switch (event.type) {
    case 'step':
      if (event.step === 'closed') steps = withStep(withStep(steps, 0, { state: 'done', note: clock }), 1, { state: 'active' })
      else if (event.step === 'launched')
        steps = withStep(withStep(steps, 1, { state: 'done', note: `${clock} · PID ${event.pid ?? '?'}` }), 2, { state: 'active' })
      else if (event.step === 'waiting-login') steps = withStep(steps, 2, { state: 'active' })
      else {
        steps = withStep(steps, 2, {
          note: event.ok ? `${clock} 已登录` : '还没检测到登录，请在微信窗口完成登录'
        })
        if (event.ok && !seenKey) steps = withStep(withStep(steps, 2, { state: 'done' }), 3, { state: 'active' })
      }
      break
    case 'attached':
      total = event.total
      solved = event.solved
      break
    case 'key':
      seenKey = true
      lastProgressAt = now
      steps = withStep(withStep(steps, 2, { state: 'done' }), 3, { state: 'active' })
      break
    case 'progress':
      solved = event.solved
      total = event.total
      lastProgressAt = now
      if (total > 0 && solved >= total) steps = withStep(steps, 3, { state: 'done' })
      break
    case 'detached':
      failed = `微信已退出（${event.reason}），捕获中断`
      steps = failActive(steps)
      break
    case 'exited':
      if (!state.settled && !failed) {
        failed = event.code === null ? '连接器已结束' : `连接器已结束（退出码 ${event.code}）`
        steps = failActive(steps)
      }
      break
    default:
      break
  }
  return { ...state, steps, solved, total, seenKey, lastProgressAt, failed, log }
}

/** 有密钥且已经安静了一段时间：判定捕获结束，后两步标成完成（连接器只打印校验通过的库）。 */
export function settleCapture(state: CaptureState, now: number): CaptureState {
  if (state.settled || state.failed || !state.seenKey || now - state.lastProgressAt < CAPTURE_QUIET_MS) return state
  const step3 =
    state.total > 0 && state.solved >= state.total
      ? state.steps[3]
      : { state: 'done' as const, note: `${state.solved}/${state.total} 个数据库可解密` }
  return {
    ...state,
    settled: true,
    steps: withStep(withStep(withStep(state.steps, 2, { state: 'done' }), 3, step3), 4, {
      state: 'done',
      note: `${state.solved}/${state.total} 个数据库可解密`
    })
  }
}
