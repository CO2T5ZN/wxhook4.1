import { describe, expect, it } from 'vitest'
import { describeEvent, parseConnectorLine, splitLines } from '../src/shared/connector'
import { CONNECTOR_PATTERN, connectorArgs } from '../src/main/procs'

describe('连接器输出解析', () => {
  it('步骤行', () => {
    expect(parseConnectorLine('[14:21:03] STEP closed')).toEqual({ type: 'step', step: 'closed', pid: undefined, ok: undefined })
    expect(parseConnectorLine('[14:21:05] STEP launched pid=26608')).toEqual({ type: 'step', step: 'launched', pid: 26608, ok: undefined })
    expect(parseConnectorLine('[14:21:06] STEP waiting-login pid=26608')).toEqual({ type: 'step', step: 'waiting-login', pid: 26608, ok: undefined })
    expect(parseConnectorLine('[14:21:20] STEP login ok=True')).toEqual({ type: 'step', step: 'login', pid: undefined, ok: true })
    expect(parseConnectorLine('[14:22:50] STEP login ok=False')?.type).toBe('step')
  })

  it('附加 / 进度 / 需要密钥', () => {
    expect(parseConnectorLine('attached pid=26404 storage=D:\\微信文件\\db_storage keys=21/22')).toEqual({
      type: 'attached',
      pid: 26404,
      solved: 21,
      total: 22
    })
    expect(parseConnectorLine('[14:21:23] SOLVED 3/23')).toEqual({ type: 'progress', solved: 3, total: 23 })
    expect(parseConnectorLine('[14:21:24] traces=101 keys=5 solved=5/23')).toEqual({ type: 'progress', solved: 5, total: 23 })
    expect(parseConnectorLine('[14:21:03] NEED_KEY wxid=wxid_abc solved=0/23')).toEqual({ type: 'need-key', solved: 0, total: 23 })
    expect(parseConnectorLine('loaded; waiting for hooks...')).toEqual({ type: 'ready' })
    expect(parseConnectorLine('[14:30:00] DETACHED reason=process-terminated crash=null')).toEqual({
      type: 'detached',
      reason: 'process-terminated',
      crash: 'null'
    })
  })

  it('密钥只留库名，64 位十六进制不会送到界面', () => {
    const key = 'a1b2c3d4'.repeat(8)
    expect(parseConnectorLine(`[14:21:06] KEY message_0.db ${key}`)).toEqual({ type: 'key', db: 'message_0.db' })
    const log = parseConnectorLine(`[14:21:06] 其它输出 key=${key}`)
    expect(log).toEqual({ type: 'log', text: '[14:21:06] 其它输出 key=〈密钥已打码〉' })
  })

  it('认不出的行归为日志；空行忽略', () => {
    expect(parseConnectorLine('   ')).toBeNull()
    expect(parseConnectorLine('migrated 2 legacy keys -> D:\\logs\\keys\\wxid\\dbkeys_map.json')).toEqual({
      type: 'log',
      text: 'migrated 2 legacy keys -> D:\\logs\\keys\\wxid\\dbkeys_map.json'
    })
    expect(parseConnectorLine('[10:00:00] STEP whatever')).toEqual({ type: 'log', text: '[10:00:00] STEP whatever' })
  })

  it('按行切分时保留半行', () => {
    expect(splitLines('a\r\nb\n')).toEqual({ lines: ['a', 'b'], rest: '' })
    expect(splitLines('a\n半')).toEqual({ lines: ['a'], rest: '半' })
    expect(splitLines('')).toEqual({ lines: [], rest: '' })
  })

  it('事件的可读文字', () => {
    expect(describeEvent({ type: 'step', step: 'launched', pid: 7 })).toBe('微信已重新启动（PID 7）')
    expect(describeEvent({ type: 'progress', solved: 2, total: 5 })).toBe('已解出 2/5')
    expect(describeEvent({ type: 'exited', code: 3 })).toBe('连接器已结束（退出码 3）')
  })
})

describe('进程管理用的常量', () => {
  it('连接器的启动参数', () => {
    expect(connectorArgs(true)).toEqual(['research/gateway.py', 'auto', '0', '--no-restart'])
    expect(connectorArgs(false)).toEqual(['research/gateway.py', 'auto', '0'])
  })

  it('识别连接器的正则：只认 research/gateway.py，不认测试文件', () => {
    const pattern = new RegExp(CONNECTOR_PATTERN)
    expect(pattern.test('"D:\\wxhook4.1\\.venv\\Scripts\\python.exe" research\\gateway.py auto 0')).toBe(true)
    expect(pattern.test('python research/gateway.py')).toBe(true)
    expect(pattern.test('python tests/test_gateway.py')).toBe(false)
    expect(pattern.test('python -m wxhook.server')).toBe(false)
    expect(pattern.test('pytest tests/test_gateway.py -q')).toBe(false)
  })
})
