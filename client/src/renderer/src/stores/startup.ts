import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { useStatusStore } from './status'
import { applyCaptureEvent, initialCapture, settleCapture, type CaptureState } from '@renderer/startup/model'
import type { EnvCheck, ProcStatus, ProcsPush } from '@shared/types'

/**
 * 启动流程：环境检测 → 引导选目录 / 版本不符给下载地址 → **等用户点"立即开始"** → 启动连接器和网关 →
 * 没有密钥时引导捕获（实时反馈）。环境检测通过后不自动往下走：用户可能在开机自启等场景下并不想马上连上微信。
 */
export type Phase =
  | 'boot'
  | 'checking'
  | 'env-ok'
  | 'missing'
  | 'mismatch'
  | 'env-error'
  | 'starting'
  | 'nokey'
  | 'capturing'
  | 'failed'
  | 'ready'

const PROC_LABEL = { connector: '连接器', server: '网关' } as const
/** 开始捕获这么久还没有任何密钥：给出提示（不算失败，连接器还在等登录） */
const NO_KEY_HINT_MS = 90000
/** 捕获成功后停留一下再进主界面 */
const ENTER_DELAY_MS = 1500

function clockNow(): string {
  const d = new Date()
  const pad = (n: number): string => String(n).padStart(2, '0')
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

function failureOf(status: ProcStatus): string | null {
  if (status.state === 'failed') return `${PROC_LABEL[status.name]}启动失败：${status.detail}`
  if (status.state === 'exited' && !(status.name === 'connector' && status.exitCode === 3)) {
    return `${PROC_LABEL[status.name]}意外退出：${status.detail}`
  }
  return null
}

export const useStartupStore = defineStore('startup', () => {
  const statusStore = useStatusStore()
  const phase = ref<Phase>('boot')
  const env = ref<EnvCheck | null>(null)
  /** 环境检测本身的出错原因，或所选目录不对时的说明 */
  const envMessage = ref('')
  /** 进程启动失败 / 捕获中断的原因 */
  const failure = ref('')
  const capture = ref<CaptureState>(initialCapture())
  const captureHint = ref('')
  /** 端口上运行的是旧版本的网关服务：界面引导用户确认后结束它 */
  const outdated = computed(() => statusStore.server?.state === 'failed' && statusStore.server.reason === 'outdated')
  const replacing = ref(false)

  let initialized = false
  let unsubscribe: (() => void) | undefined
  let watchTimer: number | undefined
  let enterTimer: number | undefined
  let captureStartedAt = 0

  /** 当前可用的解密密钥数：优先看网关的实时核对结果，网关不可用时退回环境检测时的结果 */
  function solvedNow(): number {
    return statusStore.keys?.solved ?? env.value?.keys.solved ?? 0
  }

  async function init(): Promise<void> {
    if (initialized) return
    initialized = true
    statusStore.start()
    const settings = await window.wxhook.settings.get()
    await check(settings.weixinDir ?? null)
  }

  /** 环境检测。exe：用户手选的安装目录；不传则自动查找。通过后停在"立即开始"，等用户点了再启动两个进程。 */
  async function check(exe: string | null = null): Promise<void> {
    phase.value = 'checking'
    env.value = null
    envMessage.value = ''
    failure.value = ''
    const result = await window.wxhook.env.check(exe)
    env.value = result
    if (result.error === 'internal') {
      envMessage.value = result.message || '环境检测出错'
      phase.value = 'env-error'
      return
    }
    if (!result.exe) {
      envMessage.value = result.error === 'invalid_dir' ? result.message || '' : ''
      phase.value = 'missing'
      return
    }
    if (!result.version_ok) {
      phase.value = 'mismatch'
      return
    }
    phase.value = 'env-ok'
  }

  async function pickDir(): Promise<void> {
    const dir = await window.wxhook.env.pickDir()
    if (!dir) return
    await window.wxhook.settings.set({ weixinDir: dir })
    await check(dir)
  }

  /** 启动网关和连接器。连接器带 noRestart：没有密钥时不擅自重启微信，交给界面征得同意。 */
  async function startAll(): Promise<void> {
    phase.value = 'starting'
    failure.value = ''
    const server = await window.wxhook.procs.startServer()
    if (server.reason === 'outdated') {
      // 端口上是旧版本的网关：不往下启动连接器，也不轮询（读不到数据，只会一直报跨来源错误），停在引导页等用户处理
      failure.value = server.detail
      phase.value = 'failed'
      return
    }
    statusStore.startPolling()
    const connector = await window.wxhook.procs.startConnector({ noRestart: true })
    await statusStore.refresh()
    const problems = [server, connector].map(failureOf).filter((text): text is string => text !== null)
    if (problems.length) {
      failure.value = problems.join('；')
      phase.value = 'failed'
      return
    }
    phase.value = solvedNow() > 0 ? 'ready' : 'nokey'
  }

  /** 用户确认后：结束端口上旧版本的网关服务，由客户端启动新版本，再接着走启动流程。 */
  async function replaceServer(): Promise<void> {
    if (replacing.value) return
    replacing.value = true
    try {
      await window.wxhook.procs.replaceServer()
      await startAll()
    } finally {
      replacing.value = false
    }
  }

  /** 用户同意重启微信：停掉现有连接器 → 重启微信登录捕获密钥，过程中按连接器的输出推进步骤。 */
  async function captureKeys(): Promise<void> {
    phase.value = 'capturing'
    failure.value = ''
    captureHint.value = ''
    const fresh = initialCapture()
    fresh.steps[0].state = 'active'
    capture.value = fresh
    captureStartedAt = Date.now()
    startCaptureWatch()
    const result = await window.wxhook.procs.captureKeys()
    const problem = failureOf(result)
    if (problem || result.state === 'reused' || result.state === 'stopped') {
      stopCaptureWatch()
      failure.value = problem ?? '没能停掉已经在运行的连接器，无法重启微信捕获密钥'
      phase.value = 'failed'
      return
    }
    // 连接器已附加；之后的进度全靠推送事件推进
  }

  function startCaptureWatch(): void {
    stopCaptureWatch()
    unsubscribe = statusStore.onPush((push: ProcsPush) => {
      if (!push.event || phase.value !== 'capturing') return
      capture.value = applyCaptureEvent(capture.value, push.event, Date.now(), clockNow())
      if (capture.value.failed) {
        failure.value = capture.value.failed
        stopCaptureWatch()
        phase.value = 'failed'
      }
    })
    watchTimer = window.setInterval(() => {
      if (phase.value !== 'capturing') return
      const next = settleCapture(capture.value, Date.now())
      if (next !== capture.value) {
        capture.value = next
        void statusStore.refresh()
        window.clearTimeout(enterTimer)
        enterTimer = window.setTimeout(() => {
          phase.value = 'ready'
        }, ENTER_DELAY_MS)
      } else if (!capture.value.seenKey && Date.now() - captureStartedAt > NO_KEY_HINT_MS) {
        captureHint.value = '还没有捕获到密钥：请确认微信窗口已经完成登录（可能需要在手机上确认）'
      }
    }, 500)
  }

  function stopCaptureWatch(): void {
    if (watchTimer !== undefined) window.clearInterval(watchTimer)
    watchTimer = undefined
    unsubscribe?.()
    unsubscribe = undefined
  }

  /** "稍后再说"：先进主界面，顶部保留"密钥未获取"的提示条 */
  function later(): void {
    phase.value = 'ready'
  }

  /** 回到启动流程（主界面提示条上的"获取密钥"） */
  function backToNoKey(): void {
    if (phase.value === 'ready') phase.value = solvedNow() > 0 ? 'ready' : 'nokey'
  }

  function dispose(): void {
    stopCaptureWatch()
    if (enterTimer !== undefined) window.clearTimeout(enterTimer)
    enterTimer = undefined
  }

  return {
    phase,
    env,
    envMessage,
    failure,
    capture,
    captureHint,
    outdated,
    replacing,
    init,
    check,
    pickDir,
    startAll,
    replaceServer,
    captureKeys,
    later,
    backToNoKey,
    dispose
  }
})
