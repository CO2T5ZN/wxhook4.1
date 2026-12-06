<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { trayEnabled } from '@renderer/window'

/**
 * 自绘标题栏右侧的三个窗口按钮：最小化 / 最大化（还原）/ 关闭。
 * 窗口没有系统标题栏，这组按钮固定在窗口右上角、盖在所有界面元素之上（包括弹窗的遮罩），
 * 图标是照着 Windows 11 的样式自己画的细线图形。
 */
const bridge = window.wxhook.window
const maximized = ref(false)
let unsubscribe: (() => void) | undefined

onMounted(async () => {
  maximized.value = await bridge.isMaximized()
  unsubscribe = bridge.onMaximized((value) => {
    maximized.value = value
  })
})
onBeforeUnmount(() => {
  unsubscribe?.()
})
</script>

<template>
  <div class="win-controls" role="group" aria-label="窗口控制" data-testid="win-controls">
    <button class="win-btn" type="button" title="最小化" aria-label="最小化" data-testid="win-min" @click="bridge.minimize()">
      <svg viewBox="0 0 10 10" aria-hidden="true"><line x1="0.5" y1="5.5" x2="9.5" y2="5.5" /></svg>
    </button>
    <button
      class="win-btn"
      type="button"
      :title="maximized ? '还原' : '最大化'"
      :aria-label="maximized ? '还原' : '最大化'"
      data-testid="win-max"
      :data-state="maximized ? 'restore' : 'maximize'"
      @click="bridge.toggleMaximize()"
    >
      <svg v-if="maximized" viewBox="0 0 10 10" aria-hidden="true">
        <rect x="0.5" y="2.5" width="7" height="7" rx="1.2" />
        <path d="M2.7 2.3V1.9a1.4 1.4 0 0 1 1.4-1.4h4a1.4 1.4 0 0 1 1.4 1.4v4a1.4 1.4 0 0 1-1.4 1.4h-.4" />
      </svg>
      <svg v-else viewBox="0 0 10 10" aria-hidden="true"><rect x="0.5" y="0.5" width="9" height="9" rx="1.5" /></svg>
    </button>
    <button
      class="win-btn close"
      type="button"
      :title="trayEnabled ? '关闭（收进托盘，程序继续运行）' : '关闭'"
      aria-label="关闭"
      data-testid="win-close"
      @click="bridge.close()"
    >
      <svg viewBox="0 0 10 10" aria-hidden="true"><path d="M0.8 0.8 9.2 9.2M9.2 0.8 0.8 9.2" /></svg>
    </button>
  </div>
</template>
