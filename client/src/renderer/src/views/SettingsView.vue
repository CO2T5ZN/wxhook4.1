<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { Promotion } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { api, apiBase, errorMessage } from '@renderer/api'
import type { AppSettingsModel } from '@renderer/api-types'
import { useStatusStore } from '@renderer/stores/status'

/**
 * 软件设置：收到图片后自动下载、微信掉线通知（企业微信 / 钉钉群机器人）。
 * 两个总开关改了立刻保存；提醒方式和 Webhook 地址点"保存"一起提交，地址可以先测再保存。
 */
type Channel = 'wecom' | 'dingtalk'

const CHANNELS: { key: Channel; name: string; placeholder: string }[] = [
  { key: 'wecom', name: '企业微信群机器人', placeholder: 'https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…' },
  { key: 'dingtalk', name: '钉钉群机器人', placeholder: 'https://oapi.dingtalk.com/robot/send?access_token=…' }
]

const status = useStatusStore()
const settings = ref<AppSettingsModel | null>(null)
const loading = ref(true)
const loadError = ref('')
const version = ref('')
/** 提醒方式和 Webhook 地址在界面上改，点"保存"才提交 */
const form = reactive<{ channels: Record<Channel, boolean>; webhooks: Record<Channel, string> }>({
  channels: { wecom: false, dingtalk: false },
  webhooks: { wecom: '', dingtalk: '' }
})
const saving = ref(false)
const testing = ref<Channel | null>(null)
const testResult = reactive<Record<Channel, { ok: boolean; text: string } | null>>({ wecom: null, dingtalk: null })

const dirty = computed(() => {
  const saved = settings.value
  if (!saved) return false
  return CHANNELS.some(
    (channel) => form.channels[channel.key] !== saved.channels[channel.key] || form.webhooks[channel.key] !== saved.webhooks[channel.key]
  )
})

function applyForm(): void {
  const saved = settings.value
  if (!saved) return
  form.channels = { ...saved.channels }
  form.webhooks = { ...saved.webhooks }
}

async function load(): Promise<void> {
  loading.value = true
  try {
    settings.value = await api.appSettings()
    applyForm()
    loadError.value = ''
  } catch (e) {
    loadError.value = errorMessage(e)
  } finally {
    loading.value = false
  }
}

/** 两个总开关：先改界面，保存失败再退回 */
async function toggle(key: 'auto_download' | 'offline_notify', value: boolean, label: string): Promise<void> {
  if (!settings.value) return
  const before = settings.value
  settings.value = { ...before, [key]: value }
  try {
    settings.value = (await api.saveAppSettings({ [key]: value })).settings
    ElMessage({ message: `${label}已${value ? '开启' : '关闭'}`, grouping: true })
  } catch (e) {
    settings.value = before
    ElMessage({ message: errorMessage(e), type: 'error' })
  }
}

async function save(): Promise<void> {
  if (saving.value || !settings.value) return
  saving.value = true
  try {
    settings.value = (
      await api.saveAppSettings({ channels: { ...form.channels }, webhooks: { wecom: form.webhooks.wecom.trim(), dingtalk: form.webhooks.dingtalk.trim() } })
    ).settings
    applyForm()
    testResult.wecom = testResult.dingtalk = null
    ElMessage({ message: '设置已保存', grouping: true })
  } catch (e) {
    ElMessage({ message: errorMessage(e), type: 'error' })
  } finally {
    saving.value = false
  }
}

/** 往群机器人发一条测试消息。界面上改过地址就按改过的测（不用先保存）。 */
async function sendTest(channel: Channel): Promise<void> {
  if (testing.value || !settings.value) return
  testing.value = channel
  testResult[channel] = null
  const url = form.webhooks[channel].trim()
  try {
    await api.testNotify(channel, url !== settings.value.webhooks[channel] ? url : undefined)
    testResult[channel] = { ok: true, text: '已发送，请到群里查看' }
  } catch (e) {
    testResult[channel] = { ok: false, text: errorMessage(e) }
  } finally {
    testing.value = null
  }
}

onMounted(async () => {
  await load()
  try {
    version.value = (await window.wxhook.app.info()).version
  } catch {
    version.value = ''
  }
})
</script>

<template>
  <div class="view">
    <div v-if="loading" class="card"><p class="hint">正在读取设置…</p></div>

    <div v-else-if="loadError || !settings" class="banner err" data-testid="settings-error">
      <span>读取设置失败：{{ loadError }}</span>
      <el-button size="small" class="tonal" @click="load()">重试</el-button>
    </div>

    <template v-else>
      <div class="card" data-testid="card-download">
        <div class="setting-row" style="padding-top: 0">
          <div class="setting-text">
            <div class="setting-title">收到图片后自动下载</div>
            <div class="setting-desc">收到图片后自动让微信下载清晰版本，消息面板里直接能看。关闭后图片需要手动下载。</div>
          </div>
          <el-switch
            :model-value="settings.auto_download"
            aria-label="收到图片后自动下载"
            data-testid="switch-auto-download"
            @change="toggle('auto_download', Boolean($event), '自动下载')"
          />
        </div>
      </div>

      <div class="card" data-testid="card-notify">
        <div class="setting-row" style="padding-top: 0">
          <div class="setting-text">
            <div class="setting-title">微信掉线通知</div>
            <div class="setting-desc">检测到微信退出或连接断开时，通过群机器人发送通知。</div>
          </div>
          <el-switch
            :model-value="settings.offline_notify"
            aria-label="微信掉线通知"
            data-testid="switch-notify"
            @change="toggle('offline_notify', Boolean($event), '掉线通知')"
          />
        </div>

        <div class="notify-channels" :class="{ dim: !settings.offline_notify }" data-testid="notify-channels">
          <div class="setting-title muted-title">提醒方式（可多选）</div>
          <div v-for="channel in CHANNELS" :key="channel.key" class="sub-block" :data-testid="`channel-${channel.key}`">
            <div class="setting-row" style="padding-top: 0">
              <div class="setting-text">
                <div class="setting-title">{{ channel.name }}</div>
                <div class="setting-desc">群机器人的 Webhook 地址</div>
              </div>
              <el-switch v-model="form.channels[channel.key]" :aria-label="channel.name" :data-testid="`switch-${channel.key}`" />
            </div>
            <div class="field">
              <label :for="`webhook-${channel.key}`">Webhook 地址</label>
              <el-input
                :id="`webhook-${channel.key}`"
                v-model="form.webhooks[channel.key]"
                :placeholder="channel.placeholder"
                :disabled="!form.channels[channel.key]"
                :data-testid="`webhook-${channel.key}`"
              />
            </div>
            <div class="channel-actions">
              <el-button
                plain
                size="small"
                :disabled="!form.channels[channel.key]"
                :loading="testing === channel.key"
                :data-testid="`test-${channel.key}`"
                @click="sendTest(channel.key)"
              >
                <el-icon class="ic sm"><Promotion /></el-icon>发送测试
              </el-button>
              <span
                class="test-res"
                :class="testResult[channel.key] ? (testResult[channel.key]?.ok ? 'ok' : 'bad') : ''"
                :data-testid="`test-result-${channel.key}`"
              >
                {{ testResult[channel.key]?.text ?? '' }}
              </span>
            </div>
          </div>
          <div class="save-row">
            <el-button type="primary" size="small" :loading="saving" :disabled="!dirty" data-testid="save-notify" @click="save">保存</el-button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <div>
            <div class="t">关于</div>
            <div class="d" data-testid="about">
              客户端 {{ version || '—' }} · 适配微信 {{ status.status?.dll_version || '4.1.12.55' }} · 网关 {{ apiBase().replace(/^https?:\/\//, '') }}
            </div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
