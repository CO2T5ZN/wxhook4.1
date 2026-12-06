import { computed, ref } from 'vue'
import { defineStore } from 'pinia'
import { api, errorMessage } from '@renderer/api'
import type { Status } from '@renderer/api-types'
import type { ProcsPush, ProcsSnapshot } from '@shared/types'

const POLL_MS = 5000

/** 网关状态（每 5 秒轮询）和两个子进程的状态（由主进程推送）。启动流程和主界面共用。 */
export const useStatusStore = defineStore('status', () => {
  const status = ref<Status | null>(null)
  const reachable = ref(false)
  const error = ref('')
  const procs = ref<ProcsSnapshot | null>(null)
  const listeners = new Set<(push: ProcsPush) => void>()
  let timer: number | undefined
  let unsubscribe: (() => void) | undefined
  let inFlight: Promise<void> | null = null

  async function refresh(): Promise<void> {
    if (inFlight) return inFlight
    inFlight = (async () => {
      try {
        status.value = await api.status()
        reachable.value = true
        error.value = ''
      } catch (e) {
        reachable.value = false
        status.value = null
        error.value = errorMessage(e)
      } finally {
        inFlight = null
      }
    })()
    return inFlight
  }

  /** 订阅主进程推送并读一次进程快照。不在这一步轮询网关：网关能不能用要等启动流程确认（可能是旧版本）。 */
  function start(): void {
    if (timer !== undefined || unsubscribe) return
    unsubscribe = window.wxhook.procs.onPush((push) => {
      procs.value = push.status
      for (const listener of listeners) listener(push)
    })
    void window.wxhook.procs
      .snapshot()
      .then((snapshot) => {
        procs.value = snapshot
      })
      .catch(() => undefined)
  }

  /** 开始轮询网关状态（每 5 秒）。启动流程确认网关可用后调用；重复调用没有副作用。 */
  function startPolling(): void {
    start()
    if (timer !== undefined) return
    timer = window.setInterval(() => {
      void refresh()
    }, POLL_MS)
    void refresh()
  }

  function stop(): void {
    if (timer !== undefined) window.clearInterval(timer)
    timer = undefined
    unsubscribe?.()
    unsubscribe = undefined
  }

  /** 订阅主进程推送；返回取消订阅的函数 */
  function onPush(listener: (push: ProcsPush) => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  }

  /** 仍能解密的密钥数 / 数据目录里的库数；网关核对不了时为 null */
  const keys = computed(() => {
    const value = status.value?.db_keys_verified
    return Array.isArray(value) && value.length === 2 ? { solved: value[0], total: value[1] } : null
  })

  const connector = computed(() => procs.value?.connector ?? null)
  const server = computed(() => procs.value?.server ?? null)

  return { status, reachable, error, procs, connector, server, keys, start, startPolling, stop, refresh, onPush }
})
