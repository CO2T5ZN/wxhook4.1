<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { api, errorMessage } from '@renderer/api'
import type { Keyword } from '@renderer/api-types'

/** 添加 / 编辑一条关键词规则。rule 为 null 表示添加。 */
const props = defineProps<{ modelValue: boolean; rule: Keyword | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: boolean]; saved: [keyword: Keyword] }>()

const editing = computed(() => props.rule !== null)
const keyword = ref('')
const reply = ref('')
const saving = ref(false)
const submitted = ref(false)
const serverError = ref('')

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return
    keyword.value = props.rule?.keyword ?? ''
    reply.value = props.rule?.reply ?? ''
    submitted.value = false
    serverError.value = ''
  },
  { immediate: true }
)

// 点过保存才显示"请填写"这类提示
const errors = computed(() => ({
  keyword: submitted.value && !keyword.value.trim() ? '请填写关键词' : '',
  reply: submitted.value && !reply.value.trim() ? '请填写回复内容' : ''
}))

function close(): void {
  emit('update:modelValue', false)
}

async function save(): Promise<void> {
  if (saving.value) return
  submitted.value = true
  if (!keyword.value.trim() || !reply.value.trim()) return
  saving.value = true
  serverError.value = ''
  try {
    const result = props.rule
      ? await api.updateKeyword(props.rule.id, keyword.value.trim(), reply.value.trim())
      : await api.addKeyword(keyword.value.trim(), reply.value.trim())
    emit('saved', result.keyword)
    close()
  } catch (e) {
    serverError.value = errorMessage(e)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog
    :model-value="modelValue"
    width="520px"
    :close-on-click-modal="false"
    data-testid="dlg-keyword"
    @update:model-value="close"
  >
    <template #header="{ titleId, titleClass }">
      <div>
        <h2 :id="titleId" :class="titleClass">{{ editing ? '编辑关键词' : '添加关键词' }}</h2>
        <p class="dlg-sub">收到消息里出现关键词时，回复对应内容（不区分大小写）</p>
      </div>
    </template>

    <div class="dlg-body">
      <div class="field">
        <label for="kw-keyword">关键词</label>
        <el-input id="kw-keyword" v-model="keyword" placeholder="例如：价格" maxlength="50" data-testid="kw-keyword" @keyup.enter="save" />
        <p v-if="errors.keyword" class="err-msg" data-testid="kw-err-keyword">{{ errors.keyword }}</p>
      </div>
      <div class="field">
        <label for="kw-reply">回复内容</label>
        <el-input id="kw-reply" v-model="reply" type="textarea" placeholder="命中后回复的文字" maxlength="2000" data-testid="kw-reply" />
        <p v-if="errors.reply" class="err-msg" data-testid="kw-err-reply">{{ errors.reply }}</p>
      </div>
      <p v-if="serverError" class="err-msg" data-testid="kw-server-error">{{ serverError }}</p>
    </div>

    <template #footer>
      <el-button @click="close()">取消</el-button>
      <el-button type="primary" :loading="saving" data-testid="kw-save" @click="save()">保存</el-button>
    </template>
  </el-dialog>
</template>
