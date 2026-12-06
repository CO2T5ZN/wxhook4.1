import { describe, expect, it } from 'vitest'
import { REQUIRED_PATHS, judgeOpenApi, parseListenPids } from '../src/main/procs'

const ORIGIN = 'app://wxhook'

function openapi(paths: string[] = REQUIRED_PATHS): unknown {
  return { openapi: '3.1.0', paths: Object.fromEntries(paths.map((path) => [path, { get: {} }])) }
}

describe('端口上的网关是不是当前版本', () => {
  it('接口齐全并且允许界面所在的来源访问：可以用', () => {
    expect(judgeOpenApi(openapi(), ORIGIN, ORIGIN)).toEqual({ current: true, detail: '' })
    expect(judgeOpenApi(openapi(), '*', ORIGIN).current).toBe(true)
  })

  it('缺接口（旧版本）：列出缺的是哪些', () => {
    const stale = openapi(['/api/status', '/api/contacts'])
    const verdict = judgeOpenApi(stale, ORIGIN, ORIGIN)
    expect(verdict.current).toBe(false)
    expect(verdict.detail).toBe(`缺少接口 ${REQUIRED_PATHS.slice(1).join('、')}`)
  })

  it('接口齐全但没开放给界面的来源：也用不了（界面读不到数据）', () => {
    const verdict = judgeOpenApi(openapi(), 'http://other', ORIGIN)
    expect(verdict).toEqual({ current: false, detail: '没有开放给界面的跨来源访问' })
    expect(judgeOpenApi(openapi(), null, ORIGIN).current).toBe(false)
  })

  it('接口清单读不懂', () => {
    expect(judgeOpenApi(null, ORIGIN, ORIGIN)).toEqual({ current: false, detail: '接口清单读不懂' })
    expect(judgeOpenApi({ paths: 'x' }, ORIGIN, ORIGIN).current).toBe(false)
    expect(judgeOpenApi({ paths: [] }, ORIGIN, ORIGIN).detail).toBe('接口清单读不懂')
  })
})

describe('从 netstat 的输出里找监听端口的进程', () => {
  const output = [
    '',
    'Active Connections',
    '',
    '  Proto  Local Address          Foreign Address        State           PID',
    '  TCP    127.0.0.1:8765         0.0.0.0:0              LISTENING       31188',
    '  TCP    127.0.0.1:8765         127.0.0.1:52014        ESTABLISHED     31188',
    '  TCP    127.0.0.1:52014        127.0.0.1:8765         ESTABLISHED     26956',
    '  TCP    0.0.0.0:87650         0.0.0.0:0              LISTENING       500',
    '  TCP    [::1]:8765            [::]:0                 LISTENING       31188',
    '  TCP    192.168.1.5:18765     0.0.0.0:0              LISTENING       777',
  ].join('\r\n')

  it('只取监听在指定端口上的 PID，去重', () => {
    expect(parseListenPids(output, 8765)).toEqual([31188])
  })

  it('没有监听的端口返回空；结尾没有换行也能读', () => {
    expect(parseListenPids(output, 9999)).toEqual([])
    expect(parseListenPids('  TCP    0.0.0.0:80             0.0.0.0:0              LISTENING       4', 80)).toEqual([4])
  })
})
