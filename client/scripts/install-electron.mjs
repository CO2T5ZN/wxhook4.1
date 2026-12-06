// 下载 Electron 二进制（pnpm install 之后自动执行）。
//
// Electron 45 起包里不再带安装脚本：二进制在第一次 require('electron') 时才下载，而且只认环境变量里的
// 镜像地址（.npmrc 的 electron_mirror 对它不生效）。这里在依赖装完后主动下载一次：没有另行指定时走国内镜像，
// 避免每次新装环境都卡在 GitHub 的下载上。
import { spawnSync } from 'node:child_process'
import { existsSync, readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const MIRROR = 'https://npmmirror.com/mirrors/electron/'

const require = createRequire(import.meta.url)
const electronDir = dirname(require.resolve('electron/package.json'))
const pathFile = join(electronDir, 'path.txt')
const installed = existsSync(pathFile) && existsSync(join(electronDir, 'dist', readFileSync(pathFile, 'utf-8').trim()))

if (installed) {
  console.log('Electron 二进制已存在，跳过下载')
  process.exit(0)
}

const env = { ...process.env }
if (!env.ELECTRON_MIRROR && !env.npm_config_electron_mirror) {
  env.ELECTRON_MIRROR = MIRROR
  console.log(`Electron 二进制镜像：${MIRROR}（可用环境变量 ELECTRON_MIRROR 更换）`)
}
const result = spawnSync(process.execPath, [join(electronDir, 'install.js')], { stdio: 'inherit', env })
process.exit(result.status ?? 1)
