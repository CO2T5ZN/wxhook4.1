<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Search, User } from '@element-plus/icons-vue'
import { matchesOption, type PickerType } from '@renderer/display'
import { useContactsStore } from '@renderer/stores/contacts'

/**
 * 选择联系人弹窗：群聊和联系人都可以勾选，可搜索、可按类型筛选，确定后把选中的 ID 带回给调用方。
 * 白名单、黑名单、定时消息共用。
 */
const props = defineProps<{ modelValue: boolean; selected: string[] }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; confirm: [ids: string[]] }>()

const contacts = useContactsStore()
const query = ref('')
const type = ref<PickerType>('all')
const checked = ref<string[]>([])

// 每次打开都带着调用方已选的那一份，并重新读一遍联系人
watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    checked.value = [...props.selected]
    query.value = ''
    type.value = 'all'
    void contacts.load(true)
  },
  { immediate: true }
)

const TYPES: { value: PickerType; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'group', label: '群聊' },
  { value: 'private', label: '联系人' }
]
const list = computed(() => contacts.options.filter((option) => matchesOption(option, type.value, query.value)))

function close(): void {
  emit('update:modelValue', false)
}

function confirm(): void {
  emit('confirm', [...checked.value])
  close()
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    width="760px"
    class="picker-dialog"
    append-to-body
    :close-on-click-modal="false"
    data-testid="dlg-picker"
    @update:model-value="close"
  >
    <template #header="{ titleId, titleClass }">
      <div>
        <h2 :id="titleId" :class="titleClass">选择联系人</h2>
        <p class="dlg-sub">群聊和联系人都可以选，确定后带回</p>
      </div>
    </template>

    <div class="picker-tools">
      <div class="search">
        <el-icon class="ic"><Search /></el-icon>
        <el-input v-model="query" placeholder="搜索名称、备注或微信号" aria-label="搜索联系人" clearable data-testid="picker-search" />
      </div>
      <div class="filter-chips" role="group" aria-label="类型筛选">
        <button
          v-for="item in TYPES"
          :key="item.value"
          class="fchip"
          :class="{ on: type === item.value }"
          :aria-pressed="type === item.value"
          :data-testid="`picker-type-${item.value}`"
          @click="type = item.value"
        >
          {{ item.label }}
        </button>
      </div>
    </div>

    <div class="picker-list" data-testid="picker-list">
      <div v-if="contacts.loading && !contacts.options.length" class="kw-empty">正在读取联系人…</div>
      <div v-else-if="contacts.error && !contacts.options.length" class="kw-empty">
        读取联系人失败：{{ contacts.error }}
        <div style="margin-top: 12px"><el-button size="small" plain @click="contacts.load(true)">重试</el-button></div>
      </div>
      <div v-else-if="!list.length" class="kw-empty">没有匹配的联系人</div>
      <label v-for="option in list" :key="option.id" class="pick" :data-testid="`pick-${option.id}`">
        <input v-model="checked" type="checkbox" :value="option.id" />
        <span class="avatar" :class="{ g: option.type === 'group' }">
          <el-icon class="ic"><User /></el-icon>
        </span>
        <span class="pick-main">
          <b>{{ option.name }}</b>
          <small>{{ option.sub }}</small>
        </span>
      </label>
    </div>

    <template #footer>
      <span class="grow" data-testid="picker-count">已选 {{ checked.length }} 项</span>
      <el-button @click="close()">取消</el-button>
      <el-button type="primary" data-testid="picker-ok" @click="confirm()">确定</el-button>
    </template>
  </el-dialog>
</template>
