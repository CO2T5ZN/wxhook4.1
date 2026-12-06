<script setup lang="ts">
import { onErrorCaptured, onBeforeUnmount, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import WindowControls from '@renderer/components/WindowControls.vue'
import { customFrame } from '@renderer/window'

// 界面里没被接住的异常：提示一次并打到控制台，不让整个页面白屏
onErrorCaptured((error) => {
  console.error(error)
  ElMessage({ message: `界面出错：${error instanceof Error ? error.message : String(error)}`, grouping: true })
  return false
})

// ---- 退出确认 ----
// 托盘右键菜单的"退出"：主进程把窗口显示出来后，请界面弹确认框（和界面上其它确认框一个样式）。
// ackQuit 返回 false 说明主进程没等到应答、已经改用系统的确认框，这里就不再弹。
let asking = false
async function confirmQuit(id: number): Promise<void> {
  const wanted = await window.wxhook.app.ackQuit(id)
  if (!wanted || asking) return
  asking = true
  try {
    try {
      await ElMessageBox.confirm('退出后，由客户端启动的连接器和网关会一并停止，自动回复和定时消息不再执行。', '退出程序', {
        confirmButtonText: '退出',
        cancelButtonText: '取消',
        type: 'warning'
      })
    } catch {
      return
    }
    // 退出过程中渲染进程可能先一步结束，这个调用不一定等得到结果
    await window.wxhook.app.quit().catch(() => undefined)
  } finally {
    asking = false
  }
}

let stopQuitRequests: (() => void) | undefined
onMounted(() => {
  stopQuitRequests = window.wxhook.app.onRequestQuit((id) => {
    void confirmQuit(id)
  })
})
onBeforeUnmount(() => {
  stopQuitRequests?.()
})
</script>

<template>
  <!-- 窗口没有系统标题栏时，窗口按钮固定在右上角，所有页面共用 -->
  <WindowControls v-if="customFrame" />
  <router-view />
</template>
