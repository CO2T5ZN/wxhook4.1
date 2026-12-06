<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch, type Component } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import {
  CaretRight,
  CircleCheckFilled,
  CircleCloseFilled,
  Connection,
  CopyDocument,
  FolderOpened,
  Lock,
  Platform,
  Refresh,
  TopRight,
  WarningFilled
} from '@element-plus/icons-vue'
import BrandMark from '@renderer/components/BrandMark.vue'
import { apiBase } from '@renderer/api'
import { CAPTURE_TITLES, envRows } from '@renderer/startup/model'
import { useStartupStore } from '@renderer/stores/startup'
import { useStatusStore } from '@renderer/stores/status'
import { customFrame } from '@renderer/window'
import type { ProcName, ProcStatus } from '@shared/types'

const startup = useStartupStore()
const status = useStatusStore()
const router = useRouter()

onMounted(() => {
  void startup.init()
})
onBeforeUnmount(() => {
  startup.dispose()
})

// 环境就绪（或用户选了"稍后再说"）后进主界面
watch(
  () => startup.phase,
  (phase) => {
    if (phase === 'ready') void router.replace('/main')
  },
  { immediate: true }
)

const ENV_PHASES = ['boot', 'checking', 'env-ok', 'missing', 'mismatch', 'env-error', 'starting']
const PROC_PHASES = ['starting', 'nokey', 'capturing', 'failed']

const rows = computed(() => envRows(startup.phase === 'boot' || startup.phase === 'checking' ? null : startup.env))
const showEnvCard = computed(() => ENV_PHASES.includes(startup.phase))
const showProcs = computed(() => PROC_PHASES.includes(startup.phase))
const wide = computed(() => showProcs.value)
const supportedVersion = computed(() => startup.env?.supported_version || '4.1.12.55')

interface ProcRow {
  name: ProcName
  label: string
  sub: string
  cls: '' | 'ok' | 'busy' | 'err'
  text: string
  icon: Component
}

/** 两个子进程在卡片里的样子：右侧状态胶囊 + 说明文字 */
const procRows = computed<ProcRow[]>(() => {
  const connector: ProcStatus | null = status.connector
  const server: ProcStatus | null = status.server
  const capture = startup.capture
  const connectorRow: ProcRow = { name: 'connector', label: '连接器', icon: Connection, sub: '附加到微信主进程，捕获数据库解密密钥', cls: '', text: '未启动' }
  switch (connector?.state) {
    case 'starting':
      Object.assign(connectorRow, { cls: 'busy', text: '启动中' })
      break
    case 'running':
      Object.assign(
        connectorRow,
        startup.phase === 'capturing'
          ? { cls: 'ok', text: capture.seenKey ? `运行中 · 已捕获 ${capture.solved}/${capture.total || '?'}` : '运行中 · 等待密钥' }
          : { cls: 'ok', text: connector.pid ? `运行中 · 已附加 PID ${connector.pid}` : '运行中' }
      )
      break
    case 'reused':
      Object.assign(connectorRow, { cls: 'ok', text: '运行中 · 复用已有连接器' })
      break
    case 'exited':
      Object.assign(
        connectorRow,
        connector.exitCode === 3
          ? { cls: '', text: '等待密钥', sub: '还没有可用的解密密钥，需要重启微信来捕获' }
          : { cls: 'err', text: '已退出', sub: connector.detail }
      )
      break
    case 'failed':
      Object.assign(connectorRow, { cls: 'err', text: '启动失败', sub: connector.detail })
      break
    default:
      break
  }
  const serverRow: ProcRow = { name: 'server', label: '网关', icon: Platform, sub: '本地接口服务：消息收发、发送队列', cls: '', text: '未运行' }
  switch (server?.state) {
    case 'starting':
      Object.assign(serverRow, { cls: 'busy', text: '启动中' })
      break
    case 'running':
      Object.assign(serverRow, { cls: 'ok', text: `运行中 · ${apiBase().replace(/^https?:\/\//, '')}` })
      break
    case 'reused':
      Object.assign(serverRow, { cls: 'ok', text: `运行中 · 复用 ${apiBase().replace(/^https?:\/\//, '')}` })
      break
    case 'failed':
      Object.assign(serverRow, { cls: 'err', text: '启动失败', sub: server.detail })
      break
    default:
      break
  }
  return [connectorRow, serverRow]
})

const progressPct = computed(() => {
  const { solved, total } = startup.capture
  return total > 0 ? Math.min(100, Math.round((solved / total) * 100)) : 0
})

// 实时日志始终滚到最下面
const logEl = ref<HTMLElement | null>(null)
watch(
  () => startup.capture.log.length,
  async () => {
    await nextTick()
    const el = logEl.value
    if (el) el.scrollTop = el.scrollHeight
  }
)

async function copyUrl(): Promise<void> {
  const url = startup.env?.download_url ?? ''
  try {
    await navigator.clipboard.writeText(url)
    ElMessage({ message: '下载地址已复制', grouping: true })
  } catch {
    ElMessage({ message: '复制失败，请手动选择复制', grouping: true })
  }
}

function openUrl(): void {
  const url = startup.env?.download_url
  if (url) void window.wxhook.app.openExternal(url)
}

async function recheck(): Promise<void> {
  const settings = await window.wxhook.settings.get()
  await startup.check(settings.weixinDir ?? null)
}

function enter(): void {
  void router.replace('/main')
}

/** 结束旧版本的网关服务前再确认一次：这是一个会结束进程的操作 */
async function confirmReplace(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `将结束 ${apiBase().replace(/^https?:\/\//, '')} 上运行的旧版网关服务，并由客户端启动新版本。只结束网关进程，不影响微信和连接器。`,
      '结束旧服务',
      { confirmButtonText: '结束并启动', cancelButtonText: '取消', type: 'warning' }
    )
  } catch {
    return
  }
  await startup.replaceServer()
}

function quit(): void {
  void window.wxhook.app.quit()
}
</script>

<template>
  <section class="startup" :class="{ wide, frameless: customFrame }" :data-phase="startup.phase" data-testid="startup">
    <!-- 自绘标题栏：顶部这一条用来拖动窗口，右上角是窗口按钮（WindowControls 固定在那里） -->
    <div v-if="customFrame" class="titleband" aria-hidden="true">
      <span class="win-controls-zone" />
    </div>
    <div class="brand">
      <div class="brand-logo"><BrandMark :size="56" /></div>
      <div>
        <div class="brand-name">wxhook 客户端</div>
        <div class="brand-sub">适配微信 {{ supportedVersion }}</div>
      </div>
    </div>

    <div v-if="showEnvCard" class="card startup-card" data-testid="env-card">
      <div class="card-title">环境检测</div>
      <div v-for="row in rows" :key="row.key" class="step" :class="row.state" :data-testid="`env-${row.key}`">
        <div class="step-icon">
          <span v-if="row.state === 'busy'" class="spin" />
          <el-icon v-else-if="row.state === 'ok'"><CircleCheckFilled /></el-icon>
          <el-icon v-else-if="row.state === 'err'"><CircleCloseFilled /></el-icon>
          <span v-else class="ring" />
        </div>
        <div class="step-body">
          <div class="step-title">{{ row.title }}</div>
          <div class="step-sub" :class="{ bad: row.bad }" :title="row.sub">{{ row.sub }}</div>
        </div>
      </div>
    </div>

    <!-- 环境检测通过：停在这里，等用户点"立即开始"才启动连接器和网关 -->
    <div v-if="startup.phase === 'env-ok'" class="guide ok ready" data-testid="env-ok">
      <div class="guide-icon"><el-icon class="ic lg"><CircleCheckFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">环境检测通过</div>
        <p>点击后启动连接器和网关并进入主界面，已经在运行的会直接复用。</p>
        <div class="guide-actions">
          <el-button type="primary" data-testid="start-now" @click="startup.startAll()">
            <el-icon class="ic sm"><CaretRight /></el-icon>立即开始
          </el-button>
          <el-button plain data-testid="recheck" @click="recheck()">重新检测</el-button>
        </div>
      </div>
    </div>

    <div v-if="startup.phase === 'checking' || startup.phase === 'starting'" class="card go-card" data-testid="env-ready">
      <div class="go-text">
        <span class="spin" />
        {{ startup.phase === 'checking' ? '正在检测运行环境…' : '环境就绪，正在启动连接器和网关…' }}
      </div>
      <div class="progress auto"><i /></div>
    </div>

    <div v-if="showProcs" class="card startup-card" data-testid="procs-card">
      <div v-if="startup.phase !== 'capturing'" class="card-title">服务进程</div>
      <div v-for="proc in procRows" :key="proc.name" class="proc" :data-state="status.procs?.[proc.name]?.state ?? 'none'" :data-testid="`proc-${proc.name}`">
        <div class="proc-icon"><el-icon class="ic lg"><component :is="proc.icon" /></el-icon></div>
        <div class="proc-main">
          <div class="proc-name">{{ proc.label }}</div>
          <div class="proc-sub" :title="proc.sub">{{ proc.sub }}</div>
        </div>
        <span class="pstate" :class="proc.cls" :data-testid="`proc-pill-${proc.name}`">
          <span v-if="proc.cls === 'busy'" class="spin" />
          <el-icon v-else-if="proc.cls === 'ok'" class="ic sm"><CircleCheckFilled /></el-icon>
          <el-icon v-else-if="proc.cls === 'err'" class="ic sm"><CircleCloseFilled /></el-icon>
          {{ proc.text }}
        </span>
      </div>
    </div>

    <!-- 没找到微信 -->
    <div v-if="startup.phase === 'missing'" class="guide warn" data-testid="guide-missing">
      <div class="guide-icon"><el-icon class="ic lg"><WarningFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">没有找到微信</div>
        <p v-if="startup.envMessage">{{ startup.envMessage }}</p>
        <p v-else>自动检测（注册表里的安装路径）没有找到微信。请选择微信的安装目录，也就是包含 <code>Weixin.exe</code> 的文件夹。</p>
        <div class="guide-actions">
          <el-button type="primary" @click="startup.pickDir()"><el-icon class="ic sm"><FolderOpened /></el-icon>选择安装目录</el-button>
          <el-button plain @click="recheck()">重新检测</el-button>
        </div>
      </div>
    </div>

    <!-- 版本不符 -->
    <div v-if="startup.phase === 'mismatch'" class="guide err" data-testid="guide-mismatch">
      <div class="guide-icon"><el-icon class="ic lg"><CircleCloseFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">微信版本不符合</div>
        <p>
          本客户端依赖微信 <b>{{ supportedVersion }}</b> 的内部结构，只能和这个版本连接，其它版本无法工作。请先下载并安装
          {{ supportedVersion }}，再回来重新检测。
        </p>
        <div class="codebox">
          <code data-testid="download-url">{{ startup.env?.download_url }}</code>
          <el-button text size="small" @click="copyUrl()"><el-icon class="ic sm"><CopyDocument /></el-icon>复制</el-button>
          <el-button text size="small" @click="openUrl()"><el-icon class="ic sm"><TopRight /></el-icon>打开</el-button>
        </div>
        <div class="guide-actions">
          <el-button type="primary" @click="recheck()">安装好了，重新检测</el-button>
          <el-button plain @click="startup.pickDir()">重新选择目录</el-button>
          <el-button text @click="quit()">退出</el-button>
        </div>
      </div>
    </div>

    <!-- 环境检测本身出错 -->
    <div v-if="startup.phase === 'env-error'" class="guide err" data-testid="guide-env-error">
      <div class="guide-icon"><el-icon class="ic lg"><CircleCloseFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">环境检测没有完成</div>
        <p>{{ startup.envMessage }}</p>
        <div class="guide-actions">
          <el-button type="primary" @click="recheck()">重新检测</el-button>
          <el-button plain @click="startup.pickDir()">选择安装目录</el-button>
        </div>
      </div>
    </div>

    <!-- 进程启动失败 -->
    <div v-if="startup.phase === 'failed' && !startup.outdated" class="guide err" data-testid="guide-failed">
      <div class="guide-icon"><el-icon class="ic lg"><CircleCloseFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">启动遇到问题</div>
        <p style="word-break: break-word">{{ startup.failure }}</p>
        <div class="guide-actions">
          <el-button type="primary" @click="startup.startAll()">重试</el-button>
          <el-button plain @click="recheck()">重新检测</el-button>
        </div>
      </div>
    </div>

    <!-- 端口上是旧版本的网关服务 -->
    <div v-if="startup.phase === 'failed' && startup.outdated" class="guide err" data-testid="guide-outdated">
      <div class="guide-icon"><el-icon class="ic lg"><CircleCloseFilled /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">网关需要更新</div>
        <p style="word-break: break-word">{{ status.server?.detail }}</p>
        <p>只结束网关进程，不影响微信和连接器。</p>
        <div class="guide-actions">
          <el-button type="primary" :loading="startup.replacing" data-testid="replace-server" @click="confirmReplace()">结束旧服务并由客户端启动</el-button>
          <el-button plain @click="recheck()">重新检测</el-button>
        </div>
      </div>
    </div>

    <!-- 还差密钥 -->
    <div v-if="startup.phase === 'nokey'" class="guide warn" data-testid="guide-nokey">
      <div class="guide-icon"><el-icon class="ic lg"><Lock /></el-icon></div>
      <div style="flex: 1; min-width: 0">
        <div class="guide-title">还差一步：获取数据库解密密钥（0/{{ startup.env?.keys.total || '?' }}）</div>
        <p>
          读取联系人、群成员和历史记录需要解密微信的本地数据库。密钥只在微信<b>登录的那一刻</b>产生，所以要重启微信并重新登录一次，连接器才能捕获。过程中微信会关闭十几秒，聊天记录不受影响。
        </p>
        <div class="guide-actions">
          <el-button type="primary" @click="startup.captureKeys()"><el-icon class="ic sm"><Refresh /></el-icon>重启微信并捕获密钥</el-button>
          <el-button text @click="startup.later()">稍后再说</el-button>
        </div>
      </div>
    </div>

    <!-- 密钥捕获 -->
    <div v-if="startup.phase === 'capturing'" class="card startup-card" data-testid="cap-card">
      <div class="card-title-row">
        <div class="card-title">捕获解密密钥</div>
      </div>
      <div class="capture-grid">
        <div>
          <div v-for="(step, index) in startup.capture.steps" :key="index" class="cstep" :class="step.state" :data-testid="`cap-step-${index + 1}`">
            <div class="cstep-icon">
              <span v-if="step.state === 'active'" class="spin" />
              <el-icon v-else-if="step.state === 'done'"><CircleCheckFilled /></el-icon>
              <el-icon v-else-if="step.state === 'failed'"><CircleCloseFilled /></el-icon>
              <span v-else class="ring" />
            </div>
            <div>
              <div class="cstep-title">
                {{ CAPTURE_TITLES[index] }}
                <span v-if="index === 3 && step.state === 'active'" class="mono" data-testid="cap-count">&nbsp;{{ startup.capture.solved }}/{{ startup.capture.total || '?' }}</span>
              </div>
              <div v-if="step.note" class="cstep-note">{{ step.note }}</div>
            </div>
          </div>
        </div>
        <div ref="logEl" class="clog" data-testid="cap-log">
          <div v-for="(line, index) in startup.capture.log" :key="index" class="clog-line" :class="line.tone">
            <span class="t">{{ line.time }}</span>{{ line.text }}
          </div>
        </div>
      </div>
      <div class="progress capture-foot" role="progressbar" :aria-valuenow="startup.capture.solved" aria-valuemin="0" :aria-valuemax="startup.capture.total">
        <i :style="{ width: `${progressPct}%` }" />
      </div>
      <p v-if="startup.captureHint && !startup.capture.settled" class="hint" style="margin-top: 10px">{{ startup.captureHint }}</p>
      <div v-if="startup.capture.settled" class="guide ok inline" data-testid="cap-done">
        <el-icon class="ic lg"><CircleCheckFilled /></el-icon>
        <p><b>解密成功</b>：{{ startup.capture.solved }}/{{ startup.capture.total }} 个数据库可解密，正在进入主界面…</p>
        <el-button type="primary" @click="enter()">进入主界面</el-button>
      </div>
    </div>
  </section>
</template>
