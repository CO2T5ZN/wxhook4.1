import { describe, expect, it } from 'vitest'
import type { Chatroom, Contact, RecentMessage, TaskResult } from '../src/renderer/src/api-types'
import {
  baseName,
  contactOptions,
  contentKinds,
  filterResults,
  kindLabel,
  matchesOption,
  messageCell,
  resolveUrl,
  resultText,
  rowKeys,
  taskContent,
  validateTask
} from '../src/renderer/src/display'

function row(patch: Partial<RecentMessage> = {}): RecentMessage {
  return {
    time: '14:32:08',
    chat: '产品交流群',
    chat_id: 'room@chatroom',
    source: 'group',
    sender: '张伟',
    sender_id: 'wxid_zhang',
    self: false,
    kind: 'text',
    text: '',
    summary: null,
    desc: null,
    file_name: null,
    image: null,
    svrid: '100',
    ...patch
  }
}

describe('消息内容的显示规则', () => {
  it('文本显示原文', () => {
    expect(messageCell(row({ kind: 'text', text: '今晚八点开会' }))).toEqual({ kind: 'text', text: '今晚八点开会' })
  })

  it('图片带缩略图地址和原始尺寸；本机刚发出的图片没有地址', () => {
    expect(messageCell(row({ kind: 'image', image: { url: '/api/image?to=a', width: 1600, height: 1200 } }))).toEqual({
      kind: 'image',
      url: '/api/image?to=a',
      width: 1600,
      height: 1200
    })
    expect(messageCell(row({ kind: 'image', image: { url: null, width: 0, height: 0 }, svrid: '0' }))).toMatchObject({ kind: 'image', url: null })
  })

  it('文件只显示文件名，语音只显示"语音"', () => {
    expect(messageCell(row({ kind: 'file', file_name: '需求规格说明书_v3.2.pdf', text: '别的' }))).toEqual({
      kind: 'file',
      name: '需求规格说明书_v3.2.pdf'
    })
    expect(messageCell(row({ kind: 'file', file_name: null, text: '原文不顶替文件名' }))).toEqual({ kind: 'file', name: '文件' })
    expect(messageCell(row({ kind: 'voice', text: '[语音 12"' }))).toEqual({ kind: 'voice' })
  })

  it('其它类型：有摘要显示摘要和补充说明，没有就显示"不支持该内容"', () => {
    expect(messageCell(row({ kind: 'link', summary: 'Flutter 3.44 正式发布', desc: '新增桌面端窗口管理' }))).toEqual({
      kind: 'summary',
      summary: 'Flutter 3.44 正式发布',
      desc: '新增桌面端窗口管理'
    })
    expect(messageCell(row({ kind: 'quote', summary: '回复 王芳：收到' }))).toEqual({ kind: 'summary', summary: '回复 王芳：收到', desc: null })
    for (const kind of ['sticker', 'video', 'location', 'miniprogram', 'contact_card']) {
      expect(messageCell(row({ kind, text: '就算有原文也不显示' })), kind).toEqual({ kind: 'unsupported' })
    }
    expect(messageCell(row({ kind: 'system', summary: '"李娜"邀请"周杰"加入了群聊' }))).toMatchObject({ kind: 'summary' })
  })

  it('类型标签：认识的给中文名，不认识的归到"其他"', () => {
    expect(kindLabel('text')).toBe('文本')
    expect(kindLabel('miniprogram')).toBe('小程序')
    expect(kindLabel('something-new')).toBe('其他')
  })

  it('相对地址补上网关地址，完整地址原样返回', () => {
    expect(resolveUrl('/api/image?to=a', 'http://127.0.0.1:8765')).toBe('http://127.0.0.1:8765/api/image?to=a')
    expect(resolveUrl('http://x/y.png', 'http://127.0.0.1:8765')).toBe('http://x/y.png')
  })

  it('每一行的 key 刷新前后不变，同一秒内的重复消息不会撞 key', () => {
    const first = [row({ svrid: '1' }), row({ svrid: '2' }), row({ svrid: '3', kind: 'voice' })]
    const later = [row({ svrid: '9' }), ...first]
    const keys = rowKeys(later)
    expect(keys.slice(1)).toEqual(rowKeys(first))
    expect(new Set(keys).size).toBe(keys.length)
    const [a, b] = rowKeys([row(), row()])
    expect(a).not.toBe(b)
  })
})

describe('定时任务的展示规则', () => {
  it('消息内容：文本超过 18 字截断，图片和文件只显示文件名', () => {
    const long = '明早九点例会，请准时参加，会议链接稍后发到群里'
    const badges = taskContent({ text: `  ${long}  `, image: 'D:\\素材\\会议背景图.png', file: '/tmp/纪要 模板.docx' })
    expect(badges.map((badge) => badge.kind)).toEqual(['text', 'image', 'file'])
    expect(badges[0].label).toBe(`${long.slice(0, 18)}…`)
    expect(badges[0].title).toBe(long)
    expect(badges[1].label).toBe('会议背景图.png')
    expect(badges[2].label).toBe('纪要 模板.docx')
    expect(contentKinds({ text: '', image: 'a.png', file: '' })).toBe('图片')
    expect(taskContent({ text: '', image: '', file: '' })).toEqual([])
    expect(baseName('C:\\dir\\name.tar.gz')).toBe('name.tar.gz')
  })

  it('每个联系人的状态文字', () => {
    const result = (patch: Partial<TaskResult>): TaskResult =>
      ({ wxid: 'w', name: 'n', is_group: false, state: 'pending', parts: [], error: null, done_at: null, ...patch })
    expect(resultText(result({ state: 'sent' }))).toBe('发送成功')
    expect(resultText(result({ state: 'failed', error: '发送超时' }))).toBe('发送超时')
    expect(resultText(result({ state: 'failed' }))).toBe('发送失败')
    expect(resultText(result({ state: 'sending' }))).toBe('发送中')
    expect(resultText(result({ state: 'skipped' }))).toBe('未发送')
    expect(resultText(result({ state: 'pending' }))).toBe('等待发送')
    expect(
      resultText(result({ parts: [{ kind: 'text', id: 'q1', state: 'pending', error: null }] }))
    ).toBe('排队中')
  })

  it('记录弹窗的分页：全部 / 成功 / 失败', () => {
    const results = [
      { wxid: 'a', state: 'sent' },
      { wxid: 'b', state: 'failed' },
      { wxid: 'c', state: 'pending' }
    ] as TaskResult[]
    expect(filterResults(results, 'all').map((r) => r.wxid)).toEqual(['a', 'b', 'c'])
    expect(filterResults(results, 'ok').map((r) => r.wxid)).toEqual(['a'])
    expect(filterResults(results, 'bad').map((r) => r.wxid)).toEqual(['b'])
  })

  it('提交前的检查：内容、联系人、定时时间', () => {
    const now = new Date(2026, 11, 5, 14, 30)
    const draft = { text: '  ', image: '', file: '', contacts: [], date: '2026-12-05', time: '14:00' }
    expect(validateTask(draft, now)).toEqual({
      content: '至少填写文本、图片、文件中的一种',
      contacts: '请选择至少一个联系人',
      time: '定时时间必须晚于现在'
    })
    expect(validateTask({ ...draft, date: '', time: '' }, now).time).toBe('请选择定时时间')
    expect(
      validateTask({ ...draft, text: '开会', contacts: ['a'], date: '2026-12-05', time: '14:31' }, now)
    ).toEqual({})
    // 同一分钟内也算不晚于现在
    expect(validateTask({ ...draft, contacts: ['a'], date: '2026-12-05', time: '14:30' }, now).time).toBe('定时时间必须晚于现在')
  })
})

describe('联系人列表', () => {
  const people: Contact[] = [
    { username: 'wxid_fang', nickname: '王芳', remark: '', alias: 'fang_w', display_name: '王芳', is_chatroom: false },
    { username: 'wxid_li', nickname: '李娜', remark: '同事-李娜', alias: '', display_name: '同事-李娜', is_chatroom: false },
    { username: 'wxid_bare', nickname: '', remark: '', alias: '', display_name: 'wxid_bare', is_chatroom: false },
    { username: 'room@chatroom', nickname: '旧群', remark: '', alias: '', display_name: '旧群', is_chatroom: true }
  ]
  const rooms: Chatroom[] = [
    { username: 'room@chatroom', display_name: '产品交流群', owner: '', members: new Array(3).fill(people[0]) },
    { username: 'tech@chatroom', display_name: '', owner: '', members: [] }
  ]

  it('群在前、联系人在后；名字取备注 > 昵称；第二行给群人数 / 备注 / 微信号', () => {
    const options = contactOptions(people, rooms)
    expect(options.map((option) => [option.id, option.type])).toEqual([
      ['room@chatroom', 'group'],
      ['tech@chatroom', 'group'],
      ['wxid_fang', 'private'],
      ['wxid_li', 'private'],
      ['wxid_bare', 'private']
    ])
    expect(options[0]).toMatchObject({ name: '产品交流群', sub: '群聊 · 3 人' })
    expect(options[1].name).toBe('tech@chatroom') // 没有群名就显示 ID
    expect(options[2].sub).toBe('微信号 fang_w')
    expect(options[3]).toMatchObject({ name: '同事-李娜', sub: '备注：同事-李娜' })
    expect(options[4].sub).toBe('wxid_bare')
  })

  it('按类型筛选，再按名称、备注、微信号、wxid 搜索（不区分大小写）', () => {
    const options = contactOptions(people, rooms)
    expect(options.filter((option) => matchesOption(option, 'group', ''))).toHaveLength(2)
    expect(options.filter((option) => matchesOption(option, 'private', ''))).toHaveLength(3)
    expect(options.filter((option) => matchesOption(option, 'all', '李娜')).map((o) => o.id)).toEqual(['wxid_li'])
    expect(options.filter((option) => matchesOption(option, 'all', 'FANG_W')).map((o) => o.id)).toEqual(['wxid_fang'])
    expect(options.filter((option) => matchesOption(option, 'all', 'tech@chat')).map((o) => o.id)).toEqual(['tech@chatroom'])
    expect(options.filter((option) => matchesOption(option, 'group', '李娜'))).toEqual([])
    expect(options.filter((option) => matchesOption(option, 'all', '  '))).toHaveLength(5)
  })
})
