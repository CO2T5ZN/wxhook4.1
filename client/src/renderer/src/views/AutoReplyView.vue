<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Close, Plus, User } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, errorMessage } from '@renderer/api'
import type { AiFormat, AiSettings, AutoreplyScope, AutoreplySettings, Keyword } from '@renderer/api-types'
import ContactPickerDialog from '@renderer/components/ContactPickerDialog.vue'
import KeywordDialog from '@renderer/components/KeywordDialog.vue'
import { useContactsStore } from '@renderer/stores/contacts'

/**
 * 自动回复：总开关 → 回复范围（四选一，带白 / 黑名单）→ 关键词回复 → AI 回复。
 * 开关和回复范围改了立刻保存；关键词在弹窗里保存；AI 配置填完点"保存"。
 */
const SCOPES: { value: AutoreplyScope; title: string; desc: string }[] = [
  { value: 'all', title: '回复所有人', desc: '私聊和群聊的消息都回复' },
  { value: 'group', title: '回复所有群聊', desc: '只在群聊里回复' },
  { value: 'whitelist', title: '只回复白名单', desc: '只有名单里的联系人和群会触发' },
  { value: 'blacklist', title: '不回复黑名单', desc: '名单以外的联系人和群都会触发' }
]
const LISTS = [
  { key: 'whitelist', label: '白名单' },
  { key: 'blacklist', label: '黑名单' }
] as const
type ListKey = (typeof LISTS)[number]['key']

const FORMATS: { value: AiFormat; label: string }[] = [
  { value: 'openai', label: 'OpenAI 兼容（/chat/completions）' },
  { value: 'anthropic', label: 'Anthropic（/v1/messages）' },
  { value: 'gemini', label: 'Gemini（generateContent）' }
]

const contacts = useContactsStore()

// ---- 设置与关键词 ----
const settings = ref<AutoreplySettings | null>(null)
const keywords = ref<Keyword[]>([])
const loading = ref(true)
const loadError = ref('')

async function load(): Promise<void> {
  loading.value = true
  try {
    const [saved, list, ai] = await Promise.all([api.autoreplySettings(), api.keywords(), api.aiSettings()])
    settings.value = saved
    keywords.value = list.keywords
    applyAi(ai)
    loadError.value = ''
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

/** 改一项设置：先改界面，保存失败再退回。done 是成功后的提示，空串不提示。 */
async function saveSettings(patch: Partial<AutoreplySettings>, done = ''): Promise<void> {
  if (!settings.value) return
  const before = settings.value
  settings.value = { ...before, ...patch }
  try {
    settings.value = await api.saveAutoreplySettings(patch)
    if (done) ElMessage({ message: done, grouping: true })
  } catch (e) {
    settings.value = before
    ElMessage({ message: errorMessage(e), type: 'error' })
  }
}

// ---- 白名单 / 黑名单 ----
const pickerOpen = ref(false)
const pickerTarget = ref<ListKey>('whitelist')

function openPicker(target: ListKey): void {
  pickerTarget.value = target
  pickerOpen.value = true
}

function saveList(ids: string[]): void {
  const target = pickerTarget.value
  void saveSettings({ [target]: ids } as Partial<AutoreplySettings>, `${LISTS.find((list) => list.key === target)?.label}已更新`)
}

function removeFrom(target: ListKey, id: string): void {
  const current = settings.value?.[target] ?? []
  void saveSettings({ [target]: current.filter((item) => item !== id) } as Partial<AutoreplySettings>)
}

// ---- 关键词 ----
const keywordOpen = ref(false)
const editingRule = ref<Keyword | null>(null)

function openKeyword(rule: Keyword | null): void {
  editingRule.value = rule
  keywordOpen.value = true
}

function onKeywordSaved(rule: Keyword): void {
  const index = keywords.value.findIndex((item) => item.id === rule.id)
  if (index >= 0) keywords.value.splice(index, 1, rule)
  else keywords.value.push(rule)
  ElMessage({ message: '关键词已保存', grouping: true })
}

async function removeKeyword(rule: Keyword): Promise<void> {
  try {
    await ElMessageBox.confirm(`删除后，收到含"${rule.keyword}"的消息不再自动回复。`, '删除关键词', {
      confirmButtonText: '删除',
      cancelButtonText: '取消',
      type: 'warning'
    })
  } catch {
    return
  }
  try {
    await api.removeKeyword(rule.id)
    keywords.value = keywords.value.filter((item) => item.id !== rule.id)
    ElMessage({ message: '关键词已删除', grouping: true })
  } catch (e) {
    ElMessage({ message: errorMessage(e), type: 'error' })
  }
}

// ---- AI 回复 ----
const aiEnabled = ref(false)
/** 上次保存的开关状态：保存失败时退回 */
const savedAiEnabled = ref(false)
const aiForm = reactive({ base_url: '', format: 'openai' as AiFormat, model: '', api_key: '', prompt: '' })
/** 上次保存的 Key：和输入框不一样才随保存提交 */
const savedKey = ref('')
const defaultPrompt = ref('')
const aiSaving = ref(false)
const aiTesting = ref(false)
const aiTestResult = ref<{ ok: boolean; text: string } | null>(null)

function applyAi(value: AiSettings): void {
  aiEnabled.value = value.enabled
  savedAiEnabled.value = value.enabled
  savedKey.value = value.api_key
  defaultPrompt.value = value.default_prompt ?? ''
  Object.assign(aiForm, {
    base_url: value.base_url,
    format: value.format,
    model: value.model,
    api_key: value.api_key,
    prompt: value.prompt
  })
}

/** 界面上当前的配置；Key 没改就不提交。 */
function aiPatch(): Partial<AiSettings> {
  const patch: Partial<AiSettings> = {
    base_url: aiForm.base_url.trim(),
    format: aiForm.format,
    model: aiForm.model.trim(),
    prompt: aiForm.prompt
  }
  if (aiForm.api_key !== savedKey.value) patch.api_key = aiForm.api_key
  return patch
}

/** enabled：切换 AI 回复开关时传入，连同界面上的配置一起保存（网关会检查 Base URL、模型、API Key 是否填齐）。 */
async function saveAi(enabled?: boolean): Promise<void> {
  if (aiSaving.value) return
  if (enabled !== undefined) aiEnabled.value = enabled
  aiSaving.value = true
  try {
    applyAi(await api.saveAiSettings({ ...aiPatch(), ...(enabled === undefined ? {} : { enabled }) }))
    aiTestResult.value = null
    ElMessage({ message: 'AI 回复设置已保存', grouping: true })
  } catch (e) {
    aiEnabled.value = savedAiEnabled.value
    ElMessage({ message: errorMessage(e), type: 'error' })
  } finally {
    aiSaving.value = false
  }
}

async function testAi(): Promise<void> {
  if (aiTesting.value) return
  aiTesting.value = true
  aiTestResult.value = null
  try {
    // 网关那边遇到接口限流会自动重试，最长 120 秒；请求的超时在 api.ts 里留了余量
    const result = await api.testAi(aiPatch())
    aiTestResult.value = { ok: true, text: `连接正常，模型回复：${result.reply}` }
  } catch (e) {
    aiTestResult.value = { ok: false, text: errorMessage(e) }
  } finally {
    aiTesting.value = false
  }
}

function resetPrompt(): void {
  aiForm.prompt = defaultPrompt.value
  ElMessage({ message: '已恢复默认提示词，点"保存"生效', grouping: true })
}

const masterOn = computed(() => settings.value?.enabled === true)

onMounted(() => {
  void load()
  void contacts.load()
})
</script>

<template>
  <div class="view">
    <div v-if="loading" class="card"><p class="hint">正在读取设置…</p></div>

    <div v-else-if="loadError || !settings" class="banner err" data-testid="autoreply-error">
      <span>读取自动回复设置失败：{{ loadError }}</span>
      <el-button size="small" class="tonal" @click="load()">重试</el-button>
    </div>

    <template v-else>
      <div class="card" data-testid="card-rule">
        <div class="setting-row" style="padding-top: 0">
          <div class="setting-text">
            <div class="setting-title">启用自动回复</div>
            <div class="setting-desc">总开关。关闭后下面的关键词回复和 AI 回复一并停止。</div>
          </div>
          <el-switch
            :model-value="settings.enabled"
            aria-label="启用自动回复"
            data-testid="switch-master"
            @change="saveSettings({ enabled: Boolean($event) }, '自动回复设置已保存')"
          />
        </div>

        <div class="setting-title" style="margin: 8px 0 2px">回复范围</div>
        <div class="scope-list" role="radiogroup" aria-label="回复范围">
          <label v-for="option in SCOPES" :key="option.value" class="radio" :data-testid="`scope-${option.value}`">
            <input
              type="radio"
              name="autoreply-scope"
              :value="option.value"
              :checked="settings.scope === option.value"
              @change="saveSettings({ scope: option.value }, '回复范围已保存')"
            />
            <span class="dot" />
            <span><b>{{ option.title }}</b><small>{{ option.desc }}</small></span>
          </label>
        </div>

        <div style="margin-top: 12px">
          <div v-for="list in LISTS" :key="list.key" class="list-row" :class="{ off: settings.scope !== list.key }">
            <span class="list-name">{{ list.label }}</span>
            <span class="chips" :data-testid="`chips-${list.key}`">
              <template v-if="settings[list.key].length">
                <span v-for="id in settings[list.key]" :key="id" class="chip" :data-testid="`chip-${list.key}`">
                  <el-icon class="ic sm"><User /></el-icon>
                  {{ contacts.name(id) }}
                  <button class="x" type="button" :aria-label="`移除 ${contacts.name(id)}`" :data-testid="`chip-remove-${list.key}`" @click="removeFrom(list.key, id)">
                    <el-icon class="ic sm"><Close /></el-icon>
                  </button>
                </span>
              </template>
              <span v-else class="none">未选择</span>
            </span>
            <el-button class="tonal" size="small" :data-testid="`pick-${list.key}`" @click="openPicker(list.key)">选择联系人</el-button>
          </div>
          <p v-if="contacts.error" class="hint" data-testid="contacts-error">名单里显示的是原始 ID：{{ contacts.error }}</p>
        </div>
      </div>

      <div class="card" :class="{ dim: !masterOn }" data-testid="card-kw">
        <div class="card-head">
          <div>
            <div class="t">关键词回复</div>
            <div class="d">收到的消息命中关键词时，回复对应的内容。{{ masterOn ? '' : '（总开关已关闭）' }}</div>
          </div>
          <div class="card-head-actions">
            <el-button class="tonal" size="small" data-testid="add-keyword" @click="openKeyword(null)">
              <el-icon class="ic sm"><Plus /></el-icon>添加关键词
            </el-button>
            <el-switch
              :model-value="settings.keyword_enabled"
              aria-label="启用关键词回复"
              data-testid="switch-keyword"
              @change="saveSettings({ keyword_enabled: Boolean($event) }, '关键词回复开关已保存')"
            />
          </div>
        </div>
        <div class="card-body">
          <table v-if="keywords.length" class="table" data-testid="kw-table">
            <thead>
              <tr>
                <th style="width: 200px">关键词</th>
                <th>回复内容</th>
                <th style="width: 120px">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="rule in keywords" :key="rule.id" :data-testid="`kw-row-${rule.id}`">
                <td class="kw-key">{{ rule.keyword }}</td>
                <td class="kw-reply">{{ rule.reply }}</td>
                <td>
                  <div class="row-actions">
                    <el-button text size="small" :aria-label="`编辑关键词 ${rule.keyword}`" :data-testid="`kw-edit-${rule.id}`" @click="openKeyword(rule)">编辑</el-button>
                    <el-button text size="small" :aria-label="`删除关键词 ${rule.keyword}`" :data-testid="`kw-delete-${rule.id}`" @click="removeKeyword(rule)">删除</el-button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
          <div v-else class="kw-empty" data-testid="kw-empty">还没有关键词，点右上角"添加关键词"。</div>
        </div>
      </div>

      <div class="card" :class="{ dim: !masterOn }" data-testid="card-ai">
        <div class="card-head">
          <div>
            <div class="t">AI 回复</div>
            <div class="d">调用大模型生成回复。{{ masterOn ? '' : '（总开关已关闭）' }}</div>
          </div>
          <el-switch
            :model-value="aiEnabled"
            :disabled="aiSaving"
            aria-label="启用 AI 回复"
            data-testid="switch-ai"
            @change="saveAi(Boolean($event))"
          />
        </div>
        <div class="card-body ai-form">
          <div class="field">
            <label for="ai-base">API Base URL</label>
            <el-input id="ai-base" v-model="aiForm.base_url" placeholder="https://api.openai.com/v1" data-testid="ai-base" />
            <span class="help">填到版本号这一级</span>
          </div>
          <div class="grid2">
            <div class="field">
              <label for="ai-format">消息格式</label>
              <el-select id="ai-format" v-model="aiForm.format" data-testid="ai-format">
                <el-option v-for="item in FORMATS" :key="item.value" :label="item.label" :value="item.value" />
              </el-select>
            </div>
            <div class="field">
              <label for="ai-model">模型</label>
              <el-input id="ai-model" v-model="aiForm.model" placeholder="例如 gpt-4o-mini" data-testid="ai-model" />
            </div>
          </div>
          <div class="field">
            <label for="ai-key">API Key</label>
            <el-input id="ai-key" v-model="aiForm.api_key" type="password" show-password autocomplete="off" data-testid="ai-key" />
          </div>
          <div class="field">
            <label for="ai-prompt">提示词</label>
            <el-input id="ai-prompt" v-model="aiForm.prompt" type="textarea" :rows="4" data-testid="ai-prompt" />
          </div>
          <div class="ai-actions">
            <el-button text size="small" data-testid="ai-prompt-reset" @click="resetPrompt">恢复默认</el-button>
            <span
              class="test-res"
              :class="aiTesting ? 'pending' : aiTestResult ? (aiTestResult.ok ? 'ok' : 'bad') : ''"
              data-testid="ai-test-result"
            >
              {{ aiTesting && !aiTestResult ? '正在连接…接口限流时会每 3 秒自动重试，最长约 2 分钟' : aiTestResult?.text ?? '' }}
            </span>
            <el-button plain size="small" :loading="aiTesting" data-testid="ai-test" @click="testAi">测试连接</el-button>
            <el-button type="primary" size="small" :loading="aiSaving" data-testid="ai-save" @click="saveAi()">保存</el-button>
          </div>
        </div>
      </div>
    </template>

    <ContactPickerDialog v-model="pickerOpen" :selected="settings?.[pickerTarget] ?? []" @confirm="saveList" />
    <KeywordDialog v-model="keywordOpen" :rule="editingRule" @saved="onKeywordSaved" />
  </div>
</template>
