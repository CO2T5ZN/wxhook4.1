<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ChatDotRound, Document, Picture, Plus } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errorMessage } from '@renderer/api'
import type { Task, TaskStatus } from '@renderer/api-types'
import NewTaskDialog from '@renderer/components/NewTaskDialog.vue'
import RecordDialog from '@renderer/components/RecordDialog.vue'
import { TASK_STATUS_LABEL, taskContent, type RecordTab } from '@renderer/display'
import { fmtTaskTime } from '@renderer/format'
import { useContactsStore } from '@renderer/stores/contacts'

/**
 * 定时消息：一次性任务的列表。到点后由网关逐个联系人入队发送，这里隔几秒刷新一次状态和计数。
 * 点"联系人数 / 成功 / 失败"打开发送记录，停在对应分页。
 */
const FILTERS: { value: 'all' | TaskStatus; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'pending', label: '待执行' },
  { value: 'running', label: '执行中' },
  { value: 'done', label: '已完成' },
  { value: 'failed', label: '发送失败' },
  { value: 'cancelled', label: '已取消' }
]
const IDLE_POLL_MS = 10000
const ACTIVE_POLL_MS = 3000

const contacts = useContactsStore()
const filter = ref<'all' | TaskStatus>('all')
const tasks = ref<Task[]>([])
const loading = ref(true)
const error = ref('')
const creating = ref(false)
const recordOpen = ref(false)
const recordTask = ref<Task | null>(null)
const recordTab = ref<RecordTab>('all')

let requestSeq = 0
let pollTimer: number | undefined

/** 有任务在等或正在发：刷新勤一点 */
const active = computed(() => tasks.value.some((task) => task.status === 'pending' || task.status === 'running'))

async function load(showLoading = false): Promise<void> {
  const seq = ++requestSeq
  if (showLoading) loading.value = true
  try {
    const data = await api.tasks(filter.value === 'all' ? undefined : filter.value)
    if (seq !== requestSeq) return
    tasks.value = data.tasks
    error.value = ''
  } catch (e) {
    if (seq === requestSeq) error.value = errorMessage(e)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function schedulePoll(): void {
  window.clearTimeout(pollTimer)
  pollTimer = window.setTimeout(async () => {
    await load()
    schedulePoll()
  }, active.value ? ACTIVE_POLL_MS : IDLE_POLL_MS)
}

watch(filter, () => {
  void load(true)
})

function openRecord(task: Task, tab: RecordTab): void {
  recordTask.value = task
  recordTab.value = tab
  recordOpen.value = true
}

function progress(task: Task): number {
  const { total, sent, failed } = task.counts
  return total > 0 ? Math.min(100, Math.round(((sent + failed) / total) * 100)) : 0
}

/** 已经发过（完成、全部失败）：结果数字可以点开看记录。取消的任务没发过，只写"未发送" */
function sent(task: Task): boolean {
  return task.status === 'done' || task.status === 'failed'
}

async function cancel(task: Task): Promise<void> {
  try {
    await ElMessageBox.confirm('取消后，这条任务到点不会再发送。', '取消定时任务', {
      confirmButtonText: '取消任务',
      cancelButtonText: '返回',
      type: 'warning'
    })
  } catch {
    return
  }
  try {
    const result = await api.cancelTask(task.id)
    tasks.value = tasks.value.map((item) => (item.id === task.id ? result.task : item))
    ElMessage({ message: '任务已取消', grouping: true })
  } catch (e) {
    ElMessage({ message: errorMessage(e), type: 'error' })
  }
}

onMounted(() => {
  void load(true)
  schedulePoll()
  void contacts.load()
})

onBeforeUnmount(() => window.clearTimeout(pollTimer))
</script>

<template>
  <div class="view table-page">
    <div class="filter-chips" role="group" aria-label="按状态筛选">
      <button
        v-for="item in FILTERS"
        :key="item.value"
        class="fchip"
        :class="{ on: filter === item.value }"
        :aria-pressed="filter === item.value"
        :data-testid="`task-filter-${item.value}`"
        @click="filter = item.value"
      >
        {{ item.label }}
      </button>
      <el-button type="primary" style="margin-left: auto" data-testid="new-task" @click="creating = true">
        <el-icon class="ic sm"><Plus /></el-icon>新建定时消息
      </el-button>
    </div>

    <div v-if="error" class="banner err" data-testid="task-error">
      <span>读取定时任务失败：{{ error }}</span>
      <el-button size="small" class="tonal" @click="load(true)">重试</el-button>
    </div>

    <div class="table-wrap" data-testid="task-table">
      <table class="table">
        <thead>
          <tr>
            <th>定时时间</th>
            <th>消息内容</th>
            <th style="width: 100px">接收联系人</th>
            <th style="width: 150px">状态</th>
            <th style="width: 320px">发送结果</th>
            <th style="width: 180px">操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!tasks.length">
            <td class="empty" colspan="6">{{ loading ? '正在读取…' : error ? '读取不到定时任务' : '没有这类任务' }}</td>
          </tr>
          <tr v-for="task in tasks" :key="task.id" :data-task="task.id" :data-testid="`task-${task.id}`">
            <td style="white-space: nowrap">
              <div>{{ fmtTaskTime(task.run_at).when }}</div>
              <div class="desc mono">{{ fmtTaskTime(task.run_at).date }}</div>
            </td>
            <td style="min-width: 200px">
              <div class="content-badges">
                <span v-for="badge in taskContent(task)" :key="badge.kind" class="cb" :title="badge.title">
                  <el-icon class="ic">
                    <Picture v-if="badge.kind === 'image'" />
                    <Document v-else-if="badge.kind === 'file'" />
                    <ChatDotRound v-else />
                  </el-icon>
                  <span>{{ badge.label }}</span>
                </span>
              </div>
            </td>
            <td>{{ task.counts.total }} 人</td>
            <td>
              <span class="status" :class="task.status" :data-testid="`task-status-${task.id}`">
                <span v-if="task.status === 'running'" class="spin small" />
                {{ TASK_STATUS_LABEL[task.status] }}
              </span>
              <div v-if="task.status === 'running'" class="progress" style="width: 96px; margin-top: 6px">
                <i :style="{ width: `${progress(task)}%` }" />
              </div>
              <div v-if="task.note && task.status !== 'done'" class="desc" :title="task.note">{{ task.note }}</div>
            </td>
            <td>
              <div v-if="sent(task)" class="res" :data-testid="`task-result-${task.id}`">
                <button class="link-btn" :data-testid="`num-all-${task.id}`" @click="openRecord(task, 'all')">联系人数 {{ task.counts.total }}</button>
                <span>·</span>
                <button class="link-btn" :data-testid="`num-ok-${task.id}`" @click="openRecord(task, 'ok')">成功 {{ task.counts.sent }}</button>
                <template v-if="task.status === 'done' || task.status === 'failed'">
                  <span>·</span>
                  <button class="link-btn" :data-testid="`num-bad-${task.id}`" @click="openRecord(task, 'bad')">失败 {{ task.counts.failed }}</button>
                </template>
              </div>
              <div v-else-if="task.status === 'running'" class="res">
                <button class="link-btn" :data-testid="`num-all-${task.id}`" @click="openRecord(task, 'all')">联系人数 {{ task.counts.total }}</button>
                <span>·</span>
                <button class="link-btn" :data-testid="`num-ok-${task.id}`" @click="openRecord(task, 'ok')">成功 {{ task.counts.sent }}</button>
              </div>
              <span v-else class="muted">{{ task.status === 'pending' ? '未到定时时间' : '未发送' }}</span>
            </td>
            <td>
              <div class="row-actions">
                <el-button text size="small" :data-testid="`task-record-${task.id}`" @click="openRecord(task, 'all')">查看记录</el-button>
                <el-button v-if="task.status === 'pending'" text size="small" :data-testid="`task-cancel-${task.id}`" @click="cancel(task)">取消</el-button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>

    <NewTaskDialog v-model="creating" @created="load(true)" />
    <RecordDialog v-model="recordOpen" :task="recordTask" :initial-tab="recordTab" />
  </div>
</template>
