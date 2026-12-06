<script setup lang="ts">
import { computed, ref, watch, type Component } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { AlarmClock, ChatDotRound, ChatLineRound, CircleCloseFilled, Connection, Lock, Platform, Refresh, Setting } from '@element-plus/icons-vue'
import BrandMark from '@renderer/components/BrandMark.vue'
import { apiBase } from '@renderer/api'
import { useStartupStore } from '@renderer/stores/startup'
import { useStatusStore } from '@renderer/stores/status'
import { customFrame } from '@renderer/window'
import type { ProcStatus } from '@shared/types'

const route = useRoute()
const router = useRouter()
const status = useStatusStore()
const startup = useStartupStore()

interface Tab {
  id: string
  title: string
  sub: string
  icon: Component
}

const TABS: Tab[] = [
  { id: 'messages', title: '消息', sub: '实时接收，显示最近 50 条', icon: ChatDotRound },
  { id: 'autoreply', title: '自动回复', sub: '按规则自动回复收到的消息', icon: ChatLineRound },
  { id: 'schedule', title: '定时消息', sub: '一次性任务，到点后自动加入发送队列', icon: AlarmClock },
  { id: 'settings', title: '软件设置', sub: '图片下载、掉线通知', icon: Setting }
]
const current = computed(() => TABS.find((tab) => route.path === `/main/${tab.id}`) ?? TABS[0])

// ---- 密钥是否已获取：网关的实时结果优先，拿不到时退回环境检测时的结果 ----
const keys = computed(() => status.keys ?? startup.env?.keys ?? null)
const noKey = computed(() => keys.value !== null && keys.value.solved === 0)

// ---- 微信掉线：连接器报告退出，或网关查不到微信主进程 ----
const offline = computed(() => {
  const connector = status.connector
  if (connector && (connector.state === 'exited' || connector.state === 'failed')) return true
  return status.reachable && status.status?.weixin_pid === null && connector?.state !== 'starting'
})
const offlineSince = ref('')
watch(offline, (value) => {
  if (value && !offlineSince.value) offlineSince.value = new Date().toTimeString().slice(0, 8)
  if (!value) offlineSince.value = ''
})

const weixinVersion = computed(() => status.status?.dll_version ?? startup.env?.supported_version ?? '')
const notifySent = computed(() => offline.value && (status.status?.automation ?? false))

function connectorText(connector: ProcStatus | null): { cls: string; text: string } {
  switch (connector?.state) {
    case 'running':
      return { cls: '', text: connector.pid ? `运行中 · PID ${connector.pid}` : '运行中' }
    case 'reused':
      return { cls: '', text: '运行中 · 复用已有连接器' }
    case 'starting':
      return { cls: 'dim', text: '启动中' }
    case 'exited':
    case 'failed':
      return { cls: 'dim', text: '已断开' }
    default:
      return { cls: 'dim', text: '未运行' }
  }
}
const connectorSt = computed(() => connectorText(status.connector))

const queueText = computed(() => {
  const queue = status.status?.queue
  if (!queue) return '发送队列 —'
  const pending = queue.queued + queue.running
  return pending > 0 ? `发送队列 ${pending} 条` : '发送队列空闲'
})

const reconnecting = ref(false)
async function reconnect(): Promise<void> {
  if (reconnecting.value) return
  reconnecting.value = true
  try {
    const result = await window.wxhook.procs.startConnector({ noRestart: true })
    await status.refresh()
    if (result.state === 'running' || result.state === 'reused') ElMessage({ message: '已重新连接微信', grouping: true })
    else ElMessage({ message: `重新连接没有成功：${result.detail}`, type: 'error', grouping: true })
  } finally {
    reconnecting.value = false
  }
}

function goCapture(): void {
  startup.backToNoKey()
  void router.push('/')
}
</script>

<template>
  <div class="shell" :class="{ frameless: customFrame }" data-testid="shell">
    <aside class="rail">
      <!-- 品牌标识：不是按钮，样子和下面的导航项明确分开（程序图标 + 名称 + 分隔线，没有悬停和选中态）。
           窗口没有系统标题栏时，它所在的顶部这一条就是拖动窗口的区域 -->
      <div class="rail-brand" aria-label="wxhook 客户端" data-testid="rail-brand">
        <span class="rail-brand-mark"><BrandMark variant="compact" :size="22" /></span>
        <span class="rail-brand-name">wxhook</span>
      </div>
      <div class="rail-divider" aria-hidden="true" />
      <nav class="rail-nav" aria-label="主导航">
        <button
          v-for="tab in TABS"
          :key="tab.id"
          class="rail-item"
          :class="{ active: current.id === tab.id }"
          :aria-label="tab.title"
          :aria-current="current.id === tab.id"
          :data-testid="`nav-${tab.id}`"
          @click="router.replace(`/main/${tab.id}`)"
        >
          <span class="rail-icon"><el-icon class="ic"><component :is="tab.icon" /></el-icon></span>
          <span class="rail-label">{{ tab.title }}</span>
        </button>
      </nav>
    </aside>

    <div class="page">
      <!-- 自绘标题栏在页面这一侧的部分：拖动窗口的区域，右上角是窗口按钮（WindowControls 固定在那里） -->
      <div v-if="customFrame" class="titleband" aria-hidden="true">
        <span class="win-controls-zone" />
      </div>
      <header class="appbar">
        <div>
          <h1>{{ current.title }}</h1>
          <p class="appbar-sub">{{ current.sub }}</p>
        </div>
        <div class="appbar-actions"></div>
      </header>

      <div v-if="offline" class="banner err" data-testid="banner-offline">
        <el-icon class="ic"><CircleCloseFilled /></el-icon>
        <span><b>微信连接已断开</b>（{{ offlineSince }}）{{ notifySent ? '，如已开启掉线通知，群机器人会收到提醒' : '' }}。</span>
        <el-button size="small" class="tonal" :loading="reconnecting" @click="reconnect()">重新连接</el-button>
      </div>
      <div v-if="noKey && !offline" class="banner warn" data-testid="banner-nokey">
        <el-icon class="ic"><Lock /></el-icon>
        <span>尚未获取数据库解密密钥，联系人相关功能暂不可用。</span>
        <el-button size="small" class="tonal" @click="goCapture()"><el-icon class="ic sm"><Refresh /></el-icon>获取密钥</el-button>
      </div>

      <div class="content">
        <router-view v-slot="{ Component: view }">
          <component :is="view" :key="route.path" />
        </router-view>
      </div>
    </div>

    <footer class="statusbar" data-testid="statusbar">
      <span class="st" :class="offline ? 'err' : 'ok'" data-testid="st-weixin">
        <el-icon class="ic sm"><CircleCloseFilled v-if="offline" /><ChatDotRound v-else /></el-icon>
        {{ offline ? `已掉线 ${offlineSince}` : `${weixinVersion} · 已连接` }}
      </span>
      <span class="st" :class="connectorSt.cls" data-testid="st-connector">
        <el-icon class="ic sm"><Connection /></el-icon>
        连接器 {{ connectorSt.text }}
      </span>
      <span class="st" :class="status.reachable ? '' : 'dim'" data-testid="st-server">
        <el-icon class="ic sm"><Platform /></el-icon>
        网关 {{ status.reachable ? apiBase().replace(/^https?:\/\//, '') : '不可用' }}
      </span>
      <span class="st" :class="keys === null ? 'dim' : keys.solved > 0 ? '' : 'warn'" data-testid="st-keys">
        <el-icon class="ic sm"><Lock /></el-icon>
        解密密钥 {{ keys === null ? '—' : keys.solved > 0 ? `${keys.solved}/${keys.total}` : '未获取' }}
      </span>
      <span class="st dim" style="margin-left: auto" data-testid="st-queue">{{ queueText }}</span>
    </footer>
  </div>
</template>
