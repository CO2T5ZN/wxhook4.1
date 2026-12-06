<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch, type Component } from 'vue'
import {
  Avatar,
  ChatDotRound,
  ChatLineRound,
  Document,
  Grid,
  InfoFilled,
  Link,
  Location,
  Memo,
  Microphone,
  More,
  Picture,
  Postcard,
  RefreshLeft,
  Star,
  User,
  VideoCamera
} from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { api, apiBase, errorMessage, wsUrl } from '@renderer/api'
import type { RecentMessage } from '@renderer/api-types'
import { kindLabel, messageCell, resolveUrl, rowKeys } from '@renderer/display'
import { useStatusStore } from '@renderer/stores/status'

/**
 * 消息面板：先拉最近 50 条，再接网关的 WebSocket，有新消息就重新拉一遍（新消息排在最上面）。
 * 缩略图按长宽比缩放，最大 160×120；没下载的图片可以手动下载。
 */
const LIMIT = 50
const RECONNECT_MS = 3000
const DEBOUNCE_MS = 300
const POLL_MS = 15000

const status = useStatusStore()

const KIND_ICONS: Record<string, Component> = {
  text: ChatDotRound,
  image: Picture,
  file: Document,
  voice: Microphone,
  link: Link,
  miniprogram: Grid,
  quote: ChatLineRound,
  video: VideoCamera,
  sticker: Star,
  system: InfoFilled,
  location: Location,
  contact_card: Postcard,
  revoke: RefreshLeft,
  chat_history: Memo
}

const SOURCES = [
  { value: 'all', label: '全部' },
  { value: 'group', label: '群聊' },
  { value: 'private', label: '单聊' }
] as const
type Source = (typeof SOURCES)[number]['value']

const source = ref<Source>('all')
const rows = ref<RecentMessage[]>([])
const keys = ref<string[]>([])
const cells = computed(() => rows.value.map(messageCell))
const count = ref(0)
const loading = ref(false)
const error = ref('')
/** 缩略图加载失败的行（按行记），显示成"图片未下载" */
const imageErrors = ref<Record<string, boolean>>({})
/** 网关给出的失败原因（按行记），放在悬停提示里 */
const imageHints = ref<Record<string, string>>({})
const downloading = ref<Record<string, boolean>>({})
/** 下载成功后给图片地址加时间戳，绕过浏览器的失败缓存 */
const imageVersions = ref<Record<string, number>>({})
const previewUrl = shallowRef<string | null>(null)

const countHint = computed(() => (count.value >= LIMIT ? `显示最近 ${LIMIT} 条` : `共 ${count.value} 条`))

// ---- 读取最近消息 ----
let requestSeq = 0
let inFlight: Promise<void> | null = null

/** silent：不显示加载状态（WebSocket 触发的刷新）。切换筛选后，早先发出的请求回来也不覆盖新结果。 */
function refresh(silent = true): Promise<void> {
  if (inFlight) return inFlight
  const seq = ++requestSeq
  inFlight = (async () => {
    if (!silent) loading.value = true
    try {
      const data = await api.recent(LIMIT, source.value)
      if (seq !== requestSeq) return
      rows.value = data.messages
      keys.value = rowKeys(data.messages)
      count.value = data.count
      error.value = ''
    } catch (e) {
      if (seq === requestSeq) error.value = errorMessage(e)
    } finally {
      loading.value = false
      inFlight = null
    }
  })()
  return inFlight
}

watch(source, () => {
  imageErrors.value = {}
  void refresh(false)
})

// ---- 实时消息：WebSocket 通知到了就重新拉；连不上时退回定时刷新 ----
let socket: WebSocket | null = null
let socketOpen = false
let disposed = false
let retryTimer: number | undefined
let debounceTimer: number | undefined
let pollTimer: number | undefined

function schedule(): void {
  window.clearTimeout(debounceTimer)
  debounceTimer = window.setTimeout(() => {
    void refresh()
  }, DEBOUNCE_MS)
}

function connect(): void {
  if (disposed || socket) return
  const ws = new WebSocket(wsUrl('/ws/messages'))
  socket = ws
  ws.onopen = () => {
    socketOpen = true
  }
  ws.onmessage = (event) => {
    if (typeof event.data === 'string' && event.data.trim()) schedule()
  }
  ws.onclose = () => {
    socketOpen = false
    if (socket === ws) socket = null
    if (!disposed) retryTimer = window.setTimeout(connect, RECONNECT_MS)
  }
  ws.onerror = () => ws.close()
}

// 网关重新连上（服务重启过）：重新连 WebSocket 并立刻刷新
watch(
  () => status.reachable,
  (reachable, was) => {
    if (!reachable || was) return
    socket?.close()
    void refresh(false)
  }
)

onMounted(() => {
  void refresh(false)
  connect()
  pollTimer = window.setInterval(() => {
    if (!socketOpen) void refresh()
  }, POLL_MS)
})

onBeforeUnmount(() => {
  disposed = true
  window.clearTimeout(retryTimer)
  window.clearTimeout(debounceTimer)
  window.clearInterval(pollTimer)
  socket?.close()
})

// ---- 图片 ----
function imageSrc(row: RecentMessage, key: string): string {
  const url = row.image?.url
  if (!url) return ''
  const version = imageVersions.value[key]
  return resolveUrl(url, apiBase()) + (version ? `&_=${version}` : '')
}

/** 缩略图加载失败：显示成"图片未下载"，再向网关问一下原因（放进悬停提示） */
async function onImageError(row: RecentMessage, key: string): Promise<void> {
  if (imageErrors.value[key]) return
  imageErrors.value[key] = true
  const url = row.image?.url
  if (!url) return
  try {
    const res = await fetch(resolveUrl(url, apiBase()))
    if (res.ok) return
    const data = (await res.json().catch(() => null)) as { detail?: unknown } | null
    imageHints.value[key] = typeof data?.detail === 'string' ? data.detail : `图片获取失败（HTTP ${res.status}）`
  } catch {
    // 问不到原因也照常显示"图片未下载"
  }
}

function canDownload(row: RecentMessage): boolean {
  return Boolean(row.svrid) && row.svrid !== '0'
}

/** 手动下载这条图片消息，成功后重新加载缩略图 */
async function download(row: RecentMessage, key: string): Promise<void> {
  if (!canDownload(row)) return
  downloading.value[key] = true
  try {
    await api.downloadImage(row.chat_id, row.svrid)
    delete imageErrors.value[key]
    imageVersions.value[key] = Date.now()
    ElMessage({ message: '图片已下载', grouping: true })
  } catch (e) {
    ElMessage({ message: errorMessage(e), type: 'error' })
  } finally {
    delete downloading.value[key]
  }
}
</script>

<template>
  <div class="view table-page">
    <div class="filter-chips" role="group" aria-label="按来源筛选">
      <button
        v-for="item in SOURCES"
        :key="item.value"
        class="fchip"
        :class="{ on: source === item.value }"
        :aria-pressed="source === item.value"
        :data-testid="`msg-source-${item.value}`"
        @click="source = item.value"
      >
        {{ item.label }}
      </button>
      <el-button text size="small" :loading="loading" @click="refresh(false)">刷新</el-button>
      <span class="hint" style="margin-left: auto" data-testid="msg-count">{{ countHint }}</span>
    </div>

    <div v-if="error" class="banner err" data-testid="msg-error">
      <span>读取最近消息失败：{{ error }}</span>
      <el-button size="small" class="tonal" @click="refresh(false)">重试</el-button>
    </div>

    <div class="table-wrap" data-testid="msg-table">
      <table class="table msg-table">
        <thead>
          <tr>
            <th class="c-time">时间</th>
            <th class="c-src">来源</th>
            <th class="c-sender">发送人</th>
            <th class="c-kind">类型</th>
            <th>内容</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!rows.length">
            <td class="empty" colspan="5">
              {{ loading ? '正在读取…' : error ? '读取不到最近消息' : '还没有收到消息。面板从网关启动后开始记录，新消息会实时出现在最上面。' }}
            </td>
          </tr>
          <tr v-for="(row, index) in rows" :key="keys[index]" class="msg-row" :data-kind="row.kind">
            <td class="c-time mono">{{ row.time }}</td>
            <td class="c-src">
              <div class="src-cell">
                <span class="src-badge" :class="row.source">
                  <el-icon class="ic"><User v-if="row.source === 'group'" /><Avatar v-else /></el-icon>
                  {{ row.source === 'group' ? '群聊' : '单聊' }}
                </span>
                <span class="src-name" :title="row.chat">{{ row.chat }}</span>
              </div>
            </td>
            <td class="c-sender">
              <span class="ellipsis" :title="row.sender">{{ row.sender }}</span>
              <span v-if="row.self" class="self-tag">本机发出</span>
            </td>
            <td class="c-kind">
              <span class="kind-chip">
                <el-icon class="ic"><component :is="KIND_ICONS[row.kind] ?? More" /></el-icon>
                {{ kindLabel(row.kind) }}
              </span>
            </td>
            <td>
              <div v-if="cells[index]?.kind === 'text'" class="txt">{{ cells[index].text }}</div>

              <template v-else-if="cells[index]?.kind === 'image'">
                <div v-if="!cells[index].url" class="thumb-empty">
                  <el-icon class="ic"><Picture /></el-icon>
                  <span>图片（刚发出，暂不能显示）</span>
                </div>
                <div
                  v-else-if="imageErrors[keys[index]]"
                  class="thumb-empty"
                  data-testid="thumb-missing"
                  :title="imageHints[keys[index]] || '图片未下载，可以手动下载'"
                >
                  <el-icon class="ic"><Picture /></el-icon>
                  <span class="ellipsis">图片未下载</span>
                  <el-button
                    v-if="canDownload(row)"
                    text
                    size="small"
                    :loading="Boolean(downloading[keys[index]])"
                    data-testid="dl-img"
                    @click="download(row, keys[index])"
                  >
                    下载
                  </el-button>
                </div>
                <div v-else>
                  <img
                    class="thumb"
                    :src="imageSrc(row, keys[index])"
                    :alt="`图片消息（原始尺寸 ${cells[index].width}×${cells[index].height}）`"
                    :title="cells[index].width ? `原始尺寸 ${cells[index].width}×${cells[index].height}，点击查看大图` : '点击查看大图'"
                    :data-nw="cells[index].width"
                    :data-nh="cells[index].height"
                    data-testid="thumb"
                    @error="onImageError(row, keys[index])"
                    @click="previewUrl = imageSrc(row, keys[index])"
                  />
                  <div v-if="cells[index].width" class="cap mono">{{ cells[index].width }}×{{ cells[index].height }}</div>
                </div>
              </template>

              <span v-else-if="cells[index]?.kind === 'file'" class="file-chip" :title="cells[index].name">
                <el-icon class="ic"><Document /></el-icon>
                <span>{{ cells[index].name }}</span>
              </span>

              <span v-else-if="cells[index]?.kind === 'voice'" class="voice-chip" data-testid="voice">
                <el-icon class="ic"><Microphone /></el-icon>
                语音
              </span>

              <template v-else-if="cells[index]?.kind === 'summary'">
                <div class="txt">{{ cells[index].summary }}</div>
                <div v-if="cells[index].desc" class="desc">{{ cells[index].desc }}</div>
              </template>

              <span v-else class="na" data-testid="unsupported">不支持该内容</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <el-image-viewer v-if="previewUrl" :url-list="[previewUrl]" teleported hide-on-click-modal @close="previewUrl = null" />
  </div>
</template>
