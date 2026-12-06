/**
 * 四个页面的展示规则（纯函数，不依赖 Vue 和 DOM）：消息内容怎么显示、定时任务怎么概括、联系人怎么列。
 */
import type { Chatroom, Contact, RecentMessage, Task, TaskResult, TaskStatus } from './api-types'

/** 消息类型的标签。服务端没见过的类型归到"其他"。 */
const KIND_LABELS: Record<string, string> = {
  text: '文本',
  image: '图片',
  file: '文件',
  voice: '语音',
  link: '链接',
  miniprogram: '小程序',
  quote: '引用',
  video: '视频',
  sticker: '表情',
  system: '系统',
  location: '位置',
  contact_card: '名片',
  revoke: '撤回',
  chat_history: '聊天记录',
  other: '其他'
}

export function kindLabel(kind: string): string {
  return KIND_LABELS[kind] ?? '其他'
}

export type MessageCell =
  | { kind: 'text'; text: string }
  | { kind: 'image'; url: string | null; width: number; height: number }
  | { kind: 'file'; name: string }
  | { kind: 'voice' }
  | { kind: 'summary'; summary: string; desc: string | null }
  | { kind: 'unsupported' }

/**
 * 一条消息在"内容"一栏怎么显示：
 * 文本 → 原文；图片 → 缩略图（url 为空是本机刚发出、还没有服务器 ID 的图片）；文件 → 只显示文件名；语音 → "语音"；
 * 其余类型有摘要显示摘要（可带一行补充说明），没有就显示"不支持该内容"。
 */
export function messageCell(row: RecentMessage): MessageCell {
  switch (row.kind) {
    case 'text':
      return { kind: 'text', text: row.text }
    case 'image':
      return { kind: 'image', url: row.image?.url ?? null, width: row.image?.width ?? 0, height: row.image?.height ?? 0 }
    case 'file':
      return { kind: 'file', name: row.file_name || '文件' }
    case 'voice':
      return { kind: 'voice' }
    default:
      return row.summary ? { kind: 'summary', summary: row.summary, desc: row.desc } : { kind: 'unsupported' }
  }
}

/** 相对地址（服务端给的 /api/image?…）补上网关地址；已经是完整地址的原样返回。 */
export function resolveUrl(url: string, base: string): string {
  return url.startsWith('/') ? base + url : url
}

/** 消息面板每一行的 key：同一条消息刷新前后保持不变（否则缩略图会反复重载）；同一秒内的重复消息补上序号。 */
export function rowKeys(rows: RecentMessage[]): string[] {
  const seen = new Map<string, number>()
  return rows.map((row) => {
    const base = [row.svrid, row.chat_id, row.sender_id, row.time, row.kind, row.text, row.summary ?? ''].join('|')
    const n = seen.get(base) ?? 0
    seen.set(base, n + 1)
    return n ? `${base}#${n}` : base
  })
}

// ---- 定时消息 ----

export const TASK_STATUS_LABEL: Record<TaskStatus, string> = {
  pending: '待执行',
  running: '执行中',
  done: '已完成',
  failed: '发送失败',
  cancelled: '已取消'
}

export interface ContentBadge {
  kind: 'text' | 'image' | 'file'
  label: string
  /** 完整内容，放在 title 里 */
  title: string
}

/** 路径的文件名部分（Windows 和 POSIX 的分隔符都认）。 */
export function baseName(path: string): string {
  const parts = path.split(/[\\/]/)
  return parts[parts.length - 1] || path
}

/** 定时任务的消息内容：文本、图片、文件各一个标记。文本超过 18 字截断，全文放在 title 里。 */
export function taskContent(task: Pick<Task, 'text' | 'image' | 'file'>): ContentBadge[] {
  const out: ContentBadge[] = []
  const text = (task.text ?? '').trim()
  if (text) out.push({ kind: 'text', label: text.length > 18 ? `${text.slice(0, 18)}…` : text, title: text })
  if (task.image) out.push({ kind: 'image', label: baseName(task.image), title: task.image })
  if (task.file) out.push({ kind: 'file', label: baseName(task.file), title: task.file })
  return out
}

/** "消息内容"的概括（记录弹窗的副标题）：文本 + 图片 + 文件 */
export function contentKinds(task: Pick<Task, 'text' | 'image' | 'file'>): string {
  return taskContent(task).map((badge) => ({ text: '文本', image: '图片', file: '文件' })[badge.kind]).join(' + ')
}

/** 任务里每个联系人的发送状态文字。 */
export function resultText(result: TaskResult): string {
  switch (result.state) {
    case 'sent':
      return '发送成功'
    case 'failed':
      return result.error || '发送失败'
    case 'sending':
      return '发送中'
    case 'skipped':
      return result.error || '未发送'
    default:
      return result.parts?.length ? '排队中' : '等待发送'
  }
}

export type RecordTab = 'all' | 'ok' | 'bad'

export function filterResults(results: TaskResult[], tab: RecordTab): TaskResult[] {
  if (tab === 'ok') return results.filter((result) => result.state === 'sent')
  if (tab === 'bad') return results.filter((result) => result.state === 'failed')
  return results
}

export interface TaskDraft {
  text: string
  image: string
  file: string
  contacts: string[]
  /** 本地日期 YYYY-MM-DD 和时间 HH:mm */
  date: string
  time: string
}

/** 新建定时任务提交前的检查。返回各项的错误文字，没有错误的项不出现。 */
export function validateTask(draft: TaskDraft, now = new Date()): { content?: string; contacts?: string; time?: string } {
  const errors: { content?: string; contacts?: string; time?: string } = {}
  if (!draft.text.trim() && !draft.image && !draft.file) errors.content = '至少填写文本、图片、文件中的一种'
  if (!draft.contacts.length) errors.contacts = '请选择至少一个联系人'
  if (!draft.date || !draft.time) errors.time = '请选择定时时间'
  else if (new Date(`${draft.date}T${draft.time}:00`).getTime() <= now.getTime()) errors.time = '定时时间必须晚于现在'
  return errors
}

// ---- 联系人 ----

export interface ContactOption {
  id: string
  name: string
  type: 'group' | 'private'
  /** 第二行：群人数 / 备注 / 微信号 */
  sub: string
}

/** 联系人和群的接口结果 → 选择弹窗里的列表（群在前）。名字取备注 > 昵称 > wxid。 */
export function contactOptions(contacts: Contact[], chatrooms: Chatroom[]): ContactOption[] {
  const groups = chatrooms.map((room) => ({
    id: room.username,
    name: room.display_name || room.username,
    type: 'group' as const,
    sub: `群聊 · ${room.members?.length ?? 0} 人`
  }))
  const people = contacts
    .filter((contact) => !contact.is_chatroom)
    .map((contact) => ({
      id: contact.username,
      name: contact.display_name || contact.remark || contact.nickname || contact.username,
      type: 'private' as const,
      sub: contact.remark ? `备注：${contact.remark}` : contact.alias ? `微信号 ${contact.alias}` : contact.username
    }))
  return [...groups, ...people]
}

/** 选择弹窗的筛选：按类型，再按名称、备注、微信号、wxid 搜（不区分大小写）。 */
export function matchesOption(option: ContactOption, type: 'all' | 'group' | 'private', query: string): boolean {
  if (type !== 'all' && option.type !== type) return false
  const q = query.trim().toLowerCase()
  return !q || [option.name, option.sub, option.id].some((field) => field.toLowerCase().includes(q))
}

export type PickerType = 'all' | 'group' | 'private'
