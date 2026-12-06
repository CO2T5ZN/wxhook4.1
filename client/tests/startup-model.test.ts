import { describe, expect, it } from 'vitest'
import type { EnvCheck } from '../src/shared/types'
import {
  CAPTURE_QUIET_MS,
  applyCaptureEvent,
  envRows,
  initialCapture,
  settleCapture
} from '../src/renderer/src/startup/model'

function env(patch: Partial<EnvCheck> = {}): EnvCheck {
  return {
    ok: true,
    error: null,
    message: null,
    exe: 'C:\\Program Files\\Tencent\\Weixin\\Weixin.exe',
    install_root: 'C:\\Program Files\\Tencent\\Weixin',
    version: '4.1.12.55',
    version_dirs: ['4.1.12.55'],
    supported_version: '4.1.12.55',
    version_ok: true,
    version_message: '4.1.12.55，与客户端适配',
    dll_sha256_match: true,
    weixin_pid: 6628,
    updater: ['4.1.12.55: already blocked'],
    storage_root: 'D:\\微信文件\\db_storage',
    storage_error: null,
    wxid: 'wxid_x',
    keys: { solved: 21, total: 22 },
    download_url: 'https://example.invalid/v4.1.12.55',
    ...patch
  }
}

describe('环境检测五项的显示', () => {
  it('检测中：全部转圈', () => {
    const rows = envRows(null)
    expect(rows.map((r) => r.title)).toEqual(['微信安装目录', '微信版本', '微信进程', '微信升级器', '微信数据目录'])
    expect(rows.every((r) => r.state === 'busy')).toBe(true)
  })

  it('全部通过', () => {
    const rows = envRows(env())
    expect(rows.map((r) => r.state)).toEqual(['ok', 'ok', 'ok', 'ok', 'ok'])
    expect(rows[0].sub).toBe('C:\\Program Files\\Tencent\\Weixin')
    expect(rows[2].sub).toBe('运行中，主进程 PID 6628')
    expect(rows[3].sub).toBe('已禁用，不会被自动升级')
    expect(rows[4].sub).toBe('已定位（已缓存密钥 21/22）')
  })

  it('没找到微信：目录标红，版本无法判断，后面三项不检查', () => {
    const rows = envRows(
      env({
        exe: null,
        install_root: null,
        version_ok: false,
        version_message: '安装目录下没有版本目录（形如 4.1.12.55）',
        version: null,
        keys: { solved: 0, total: 0 }
      })
    )
    expect(rows.map((r) => r.state)).toEqual(['err', 'skip', 'skip', 'skip', 'skip'])
    expect(rows[0].sub).toBe('未检测到')
    expect(rows[0].bad).toBe(true)
    expect(rows[1].sub).toBe('安装目录下没有版本目录（形如 4.1.12.55）')
    expect(rows[2].sub).toBe('没有安装目录，未检查')
  })

  it('没找到微信且没有版本信息时，版本一栏写明无法判断', () => {
    const rows = envRows(env({ exe: null, install_root: null, version_ok: false, version_message: null, version: null }))
    expect(rows[1].sub).toBe('没有安装目录，无法判断')
  })

  it('版本不符：版本标红，后面三项不检查', () => {
    const rows = envRows(env({ version: '4.1.10.27', version_ok: false, version_message: '检测到 4.1.10.27，不受支持，需要 4.1.12.55' }))
    expect(rows.map((r) => r.state)).toEqual(['ok', 'err', 'skip', 'skip', 'skip'])
    expect(rows[1].bad).toBe(true)
    expect(rows[2].sub).toBe('版本不符，未检查')
  })

  it('微信没运行、升级器没检查、数据目录读不到时如实显示', () => {
    const rows = envRows(env({ weixin_pid: null, updater: [], storage_root: null, storage_error: '读不到微信数据目录', keys: { solved: 0, total: 0 } }))
    expect(rows[2].sub).toBe('未运行（连接器会自动拉起）')
    expect(rows[3]).toMatchObject({ state: 'skip', sub: '未检查' })
    expect(rows[4]).toMatchObject({ state: 'skip', sub: '读不到微信数据目录' })
  })
})

describe('密钥捕获的步骤', () => {
  const clock = '14:21:03'

  it('按连接器的输出逐步推进', () => {
    let state = initialCapture()
    expect(state.steps.map((s) => s.state)).toEqual(['pending', 'pending', 'pending', 'pending', 'pending'])
    state = applyCaptureEvent(state, { type: 'step', step: 'closed' }, 1000, clock)
    expect(state.steps.map((s) => s.state)).toEqual(['done', 'active', 'pending', 'pending', 'pending'])
    state = applyCaptureEvent(state, { type: 'step', step: 'launched', pid: 26608 }, 2000, clock)
    expect(state.steps.map((s) => s.state)).toEqual(['done', 'done', 'active', 'pending', 'pending'])
    expect(state.steps[1].note).toBe('14:21:03 · PID 26608')
    state = applyCaptureEvent(state, { type: 'attached', pid: 26608, solved: 0, total: 23 }, 2500, clock)
    expect(state.total).toBe(23)
    state = applyCaptureEvent(state, { type: 'key', db: 'message_0.db' }, 3000, clock)
    expect(state.steps.map((s) => s.state)).toEqual(['done', 'done', 'done', 'active', 'pending'])
    expect(state.seenKey).toBe(true)
    state = applyCaptureEvent(state, { type: 'progress', solved: 5, total: 23 }, 3500, clock)
    expect(state.solved).toBe(5)
    expect(settleCapture(state, 3500 + CAPTURE_QUIET_MS - 1)).toBe(state)           // 还在安静期内：不结束
    const done = settleCapture(state, 3500 + CAPTURE_QUIET_MS)
    expect(done.settled).toBe(true)
    expect(done.steps.map((s) => s.state)).toEqual(['done', 'done', 'done', 'done', 'done'])
    expect(done.steps[4].note).toBe('5/23 个数据库可解密')
    expect(state.settled).toBe(false)                                              // 不改动传入的状态
  })

  it('全部解出时第三步的进度直接完成；密钥不会出现在日志里', () => {
    let state = initialCapture()
    state = applyCaptureEvent(state, { type: 'key', db: 'contact.db' }, 1000, clock)
    state = applyCaptureEvent(state, { type: 'progress', solved: 2, total: 2 }, 1100, clock)
    expect(state.steps[3].state).toBe('done')
    expect(state.log.map((l) => l.text)).toEqual(['KEY contact.db', '已解出 2/2'])
  })

  it('90 秒内没登录：停在等待登录这一步并说明', () => {
    let state = initialCapture()
    state = applyCaptureEvent(state, { type: 'step', step: 'launched', pid: 1 }, 1, clock)
    state = applyCaptureEvent(state, { type: 'step', step: 'waiting-login', pid: 1 }, 2, clock)
    state = applyCaptureEvent(state, { type: 'step', step: 'login', ok: false }, 3, clock)
    expect(state.steps[2]).toMatchObject({ state: 'active', note: '还没检测到登录，请在微信窗口完成登录' })
    expect(state.failed).toBe('')
    state = applyCaptureEvent(state, { type: 'step', step: 'login', ok: true }, 4, clock)
    expect(state.steps.map((s) => s.state)).toEqual(['pending', 'done', 'done', 'active', 'pending'])
    expect(state.steps[2].note).toBe('14:21:03 已登录')
  })

  it('微信退出或连接器结束：进行中的那一步标成失败', () => {
    let state = initialCapture()
    state.steps[0].state = 'active'
    const detached = applyCaptureEvent(state, { type: 'detached', reason: 'process-terminated', crash: 'null' }, 1, clock)
    expect(detached.failed).toBe('微信已退出（process-terminated），捕获中断')
    expect(detached.steps[0].state).toBe('failed')
    const exited = applyCaptureEvent(state, { type: 'exited', code: 3 }, 1, clock)
    expect(exited.failed).toBe('连接器已结束（退出码 3）')
    expect(exited.steps[0].state).toBe('failed')
  })

  it('一个密钥都没有时不会判定结束', () => {
    let state = initialCapture()
    state = applyCaptureEvent(state, { type: 'attached', pid: 1, solved: 0, total: 23 }, 1, clock)
    expect(settleCapture(state, 99999999)).toBe(state)
  })
})
