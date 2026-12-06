<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { Close, Paperclip, Picture, User } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { api, errorMessage } from '@renderer/api'
import { baseName, validateTask, type TaskDraft } from '@renderer/display'
import { localTimestamp, todayString } from '@renderer/format'
import { useContactsStore } from '@renderer/stores/contacts'
import ContactPickerDialog from './ContactPickerDialog.vue'

/** 新建定时消息：消息内容（文本 / 图片 / 文件任意组合）+ 接收联系人 + 定时时间。一次性任务。 */
const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; created: [] }>()

const contacts = useContactsStore()
const pickerOpen = ref(false)
const submitting = ref(false)
type DraftErrors = ReturnType<typeof validateTask> & { server?: string }
const errors = ref<DraftErrors>({})

/** 默认：今天、十分钟后的下一个整分 */
function freshDraft(): TaskDraft {
  const soon = new Date(Date.now() + 10 * 60000)
  const pad = (n: number): string => String(n).padStart(2, '0')
  return { text: '', image: '', file: '', contacts: [], date: todayString(), time: `${pad(soon.getHours())}:${pad(soon.getMinutes())}` }
}

const draft = reactive<TaskDraft>(freshDraft())

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    Object.assign(draft, freshDraft())
    errors.value = {}
  },
  { immediate: true }
)

function close(): void {
  emit('update:modelValue', false)
}

/** 图片 / 文件要本机路径：打开系统文件选择框 */
async function pickPath(kind: 'image' | 'file'): Promise<void> {
  const path = await window.wxhook.dialog.pickFile(kind, kind === 'image' ? '选择图片' : '选择文件')
  if (!path) return
  draft[kind] = path
  if (errors.value.content) errors.value = validateTask(draft)
}

async function create(): Promise<void> {
  if (submitting.value) return
  errors.value = validateTask(draft)
  if (Object.keys(errors.value).length) return
  submitting.value = true
  try {
    await api.createTask({
      run_at: localTimestamp(draft.date, draft.time),
      ...(draft.text.trim() ? { text: draft.text.trim() } : {}),
      ...(draft.image ? { image_path: draft.image } : {}),
      ...(draft.file ? { file_path: draft.file } : {}),
      contacts: draft.contacts
    })
    emit('created')
    close()
    ElMessage({ message: '定时任务已创建', grouping: true })
  } catch (e) {
    errors.value = { server: errorMessage(e) }
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    width="880px"
    class="task-dialog"
    :close-on-click-modal="false"
    data-testid="dlg-task"
    @update:model-value="close"
  >
    <template #header="{ titleId, titleClass }">
      <div>
        <h2 :id="titleId" :class="titleClass">新建定时消息</h2>
        <p class="dlg-sub">一次性任务：到点后自动加入发送队列</p>
      </div>
    </template>

    <div class="dlg-body">
      <div class="nt-section">
        <h3>消息内容</h3>
        <div class="field">
          <label for="nt-text">文本</label>
          <el-input id="nt-text" v-model="draft.text" type="textarea" placeholder="要发送的文字，可以不填" data-testid="nt-text" />
        </div>
        <div class="nt-picks">
          <el-button plain size="small" data-testid="nt-pick-image" @click="pickPath('image')">
            <el-icon class="ic sm"><Picture /></el-icon>选择图片
          </el-button>
          <el-button plain size="small" data-testid="nt-pick-file" @click="pickPath('file')">
            <el-icon class="ic sm"><Paperclip /></el-icon>选择文件
          </el-button>
        </div>
        <div class="nt-picks" data-testid="nt-files">
          <span v-if="draft.image" class="chip" :title="draft.image" data-testid="nt-file-image">
            <el-icon class="ic sm"><Picture /></el-icon>
            <span class="ellipsis">{{ baseName(draft.image) }}</span>
            <button class="x" type="button" aria-label="移除图片" @click="draft.image = ''">
              <el-icon class="ic sm"><Close /></el-icon>
            </button>
          </span>
          <span v-if="draft.file" class="chip" :title="draft.file" data-testid="nt-file-file">
            <el-icon class="ic sm"><Paperclip /></el-icon>
            <span class="ellipsis">{{ baseName(draft.file) }}</span>
            <button class="x" type="button" aria-label="移除文件" @click="draft.file = ''">
              <el-icon class="ic sm"><Close /></el-icon>
            </button>
          </span>
        </div>
        <p v-if="errors.content" class="err-msg" data-testid="nt-err-content">{{ errors.content }}</p>
        <p class="hint">同时设置多种内容时，会按 文本 → 图片 → 文件 的顺序分别发送。</p>
      </div>

      <div class="nt-section">
        <h3>接收联系人</h3>
        <div class="chips" data-testid="nt-contacts">
          <template v-if="draft.contacts.length">
            <span v-for="id in draft.contacts" :key="id" class="chip" :data-testid="`nt-contact-${id}`">
              <el-icon class="ic sm"><User /></el-icon>
              <span class="ellipsis">{{ contacts.name(id) }}</span>
              <button class="x" type="button" :aria-label="`移除 ${contacts.name(id)}`" @click="draft.contacts = draft.contacts.filter((item) => item !== id)">
                <el-icon class="ic sm"><Close /></el-icon>
              </button>
            </span>
          </template>
          <span v-else class="none">还没有选择联系人</span>
        </div>
        <div>
          <el-button class="tonal" size="small" data-testid="nt-pick-contact" @click="pickerOpen = true">
            <el-icon class="ic sm"><User /></el-icon>选择联系人
          </el-button>
        </div>
        <p v-if="errors.contacts" class="err-msg" data-testid="nt-err-contacts">{{ errors.contacts }}</p>
      </div>

      <div class="nt-section">
        <h3>定时时间</h3>
        <div class="nt-time">
          <div class="field">
            <label for="nt-date">日期</label>
            <el-date-picker id="nt-date" v-model="draft.date" type="date" value-format="YYYY-MM-DD" :clearable="false" data-testid="nt-date" />
          </div>
          <div class="field">
            <label for="nt-time">时间（精确到分）</label>
            <!-- save-on-blur：允许直接用键盘输入时间（默认会丢掉手输的值） -->
            <el-time-picker
              id="nt-time"
              v-model="draft.time"
              format="HH:mm"
              value-format="HH:mm"
              :clearable="false"
              save-on-blur
              data-testid="nt-time"
            />
          </div>
        </div>
        <p v-if="errors.time" class="err-msg" data-testid="nt-err-time">{{ errors.time }}</p>
      </div>

      <p v-if="errors.server" class="err-msg" data-testid="nt-server-error">{{ errors.server }}</p>
    </div>

    <template #footer>
      <el-button @click="close()">取消</el-button>
      <el-button type="primary" :loading="submitting" data-testid="nt-create" @click="create">创建任务</el-button>
    </template>

    <ContactPickerDialog v-model="pickerOpen" :selected="draft.contacts" @confirm="(ids) => (draft.contacts = ids)" />
  </el-dialog>
</template>
