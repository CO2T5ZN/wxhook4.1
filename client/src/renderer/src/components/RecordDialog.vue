<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { CircleCheckFilled, CircleCloseFilled, Clock, User } from '@element-plus/icons-vue'
import { api, errorMessage } from '@renderer/api'
import type { Task, TaskDetail } from '@renderer/api-types'
import { contentKinds, filterResults, resultText, type RecordTab } from '@renderer/display'
import { fmtClock, fmtTaskTime } from '@renderer/format'

/** 发送记录：一个定时任务里每个联系人的发送结果，分 全部 / 成功 / 失败 三页。执行中的任务打开时自动刷新。 */
const props = defineProps<{ modelValue: boolean; task: Task | null; initialTab?: RecordTab }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()

const detail = ref<TaskDetail | null>(null)
const loading = ref(false)
const error = ref('')
const tab = ref<RecordTab>('all')
let timer: number | undefined
let requestSeq = 0

const all = computed(() => detail.value?.results ?? [])
const tabs = computed(() => {
  const sent = all.value.filter((result) => result.state === 'sent').length
  const failed = all.value.filter((result) => result.state === 'failed').length
  const list: { key: RecordTab; label: string; count: number }[] = [
    { key: 'all' as const, label: '全部', count: all.value.length },
    { key: 'ok' as const, label: '成功', count: sent }
  ]
  // 没发完时"失败"数还会变，等任务结束再给这一页
  const status = detail.value?.status
  if (status === 'done' || status === 'failed' || status === 'cancelled') list.push({ key: 'bad' as const, label: '失败', count: failed })
  return list
})
const results = computed(() => filterResults(all.value, tab.value))
const sub = computed(() =>
  detail.value ? `${fmtTaskTime(detail.value.run_at).when} · ${contentKinds(detail.value)} · ${detail.value.counts.total} 个联系人` : ''
)

async function load(): Promise<void> {
  const id = props.task?.id
  if (id === undefined) return
  const seq = ++requestSeq
  try {
    const value = await api.task(id)
    if (seq !== requestSeq) return
    detail.value = value
    error.value = ''
  } catch (e) {
    if (seq === requestSeq) error.value = errorMessage(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

watch(
  () => props.modelValue,
  (open) => {
    window.clearInterval(timer)
    if (!open) return
    tab.value = props.initialTab ?? 'all'
    detail.value = null
    error.value = ''
    loading.value = true
    void load()
    // 任务还在执行：结果会陆续回来
    timer = window.setInterval(() => {
      const status = detail.value?.status
      if (status === 'pending' || status === 'running') void load()
    }, 3000)
  },
  { immediate: true }
)

onBeforeUnmount(() => window.clearInterval(timer))

function close(): void {
  emit('update:modelValue', false)
}

function timeOf(seconds: number | null): string {
  return seconds ? fmtClock(new Date(seconds * 1000)) : ''
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    width="880px"
    class="record-dialog"
    :close-on-click-modal="false"
    data-testid="dlg-record"
    @update:model-value="close"
  >
    <template #header="{ titleId, titleClass }">
      <div>
        <h2 :id="titleId" :class="titleClass">发送记录</h2>
        <p class="dlg-sub" data-testid="rec-sub">{{ sub }}</p>
      </div>
    </template>

    <div class="tabs" role="tablist">
      <button
        v-for="item in tabs"
        :key="item.key"
        class="tab"
        :class="{ on: tab === item.key }"
        role="tab"
        :aria-selected="tab === item.key"
        :data-testid="`rec-tab-${item.key}`"
        @click="tab = item.key"
      >
        {{ item.label }} {{ item.count }}
      </button>
    </div>

    <div class="rec-list" data-testid="rec-list">
      <div v-if="loading && !detail" class="kw-empty">正在读取记录…</div>
      <div v-else-if="error" class="kw-empty">
        读取记录失败：{{ error }}
        <div style="margin-top: 12px"><el-button size="small" plain @click="load()">重试</el-button></div>
      </div>
      <div v-else-if="!results.length" class="kw-empty">没有这类记录</div>
      <div
        v-for="result in results"
        :key="result.wxid"
        class="rec-row"
        :class="result.state === 'sent' ? 'ok' : result.state === 'failed' ? 'bad' : 'wait'"
        :data-testid="`rec-${result.wxid}`"
      >
        <span class="avatar" :class="{ g: result.is_group }"><el-icon class="ic sm"><User /></el-icon></span>
        <span class="rec-name" :title="result.name">{{ result.name }}</span>
        <span class="src-badge" :class="result.is_group ? 'group' : 'private'">{{ result.is_group ? '群聊' : '单聊' }}</span>
        <span class="rec-status" :title="resultText(result)">
          <el-icon class="ic">
            <CircleCheckFilled v-if="result.state === 'sent'" />
            <CircleCloseFilled v-else-if="result.state === 'failed'" />
            <Clock v-else />
          </el-icon>
          <span>{{ resultText(result) }}</span>
        </span>
        <span class="rec-time mono">{{ timeOf(result.done_at) }}</span>
      </div>
    </div>

    <template #footer>
      <el-button class="tonal" @click="close()">关闭</el-button>
    </template>
  </el-dialog>
</template>
