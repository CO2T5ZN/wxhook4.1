import { existsSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'

/** 项目根目录的标志：同时有 wxhook/server.py（网关）和 research/gateway.py（连接器）。 */
export function isProjectRoot(dir: string): boolean {
  return existsSync(join(dir, 'wxhook', 'server.py')) && existsSync(join(dir, 'research', 'gateway.py'))
}

/** 从 start 逐级往上找项目根目录；找不到返回 null。 */
export function findProjectRoot(start: string): string | null {
  let dir = resolve(start)
  for (let i = 0; i < 8; i++) {
    if (isProjectRoot(dir)) return dir
    const parent = dirname(dir)
    if (parent === dir) break
    dir = parent
  }
  return null
}

/**
 * 客户端所在目录对应的项目根目录。第一期只支持从项目目录启动：依次看环境变量 WXHOOK_ROOT、
 * 当前工作目录、应用目录、编译产物目录（out/main 的上两级是 client）。
 */
export function locateProjectRoot(candidates: (string | undefined)[]): string | null {
  for (const candidate of candidates) {
    if (candidate) {
      const root = findProjectRoot(candidate)
      if (root) return root
    }
  }
  // 从 out/main 往上只能到 client；项目根在 client 的上一级，所以再从 client 的上一级找一次
  for (const candidate of candidates) {
    if (candidate) {
      const root = findProjectRoot(resolve(candidate, '..'))
      if (root) return root
    }
  }
  return null
}

/** 项目虚拟环境里的 Python：环境变量 WXHOOK_PYTHON 优先，其次 <项目根>/.venv。找不到返回 null。 */
export function findPython(root: string): string | null {
  const fromEnv = process.env.WXHOOK_PYTHON
  if (fromEnv) return fromEnv
  const candidate = process.platform === 'win32' ? join(root, '.venv', 'Scripts', 'python.exe') : join(root, '.venv', 'bin', 'python')
  return existsSync(candidate) ? candidate : null
}
