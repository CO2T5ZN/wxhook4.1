<script setup lang="ts">
import { getCurrentInstance } from 'vue'
import { robotIconSvg } from '@shared/robot-icon.mjs'

/**
 * 程序图标（机器人）。图样只有一个来源（src/shared/robot-icon.mjs），
 * 窗口、任务栏、托盘用的位图（build/）也是 scripts/make-icons.mjs 从它生成的。
 * variant：full 带天线和嘴，适合大尺寸；compact 只有头和眼睛，尺寸小时更清楚。
 */
const props = withDefaults(defineProps<{ variant?: 'full' | 'compact'; size?: number }>(), { variant: 'full', size: 56 })

// 渐变靠 id 引用，同一页面里放多个图标时 id 不能重复：用组件实例的编号
const uid = getCurrentInstance()?.uid ?? 0
const svg = robotIconSvg({ variant: props.variant, size: props.size, id: `wxhook-tile-${uid}` })
</script>

<template>
  <span class="brand-mark" :style="{ width: `${size}px`, height: `${size}px` }" v-html="svg" />
</template>
