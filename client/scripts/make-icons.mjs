// 生成程序图标的位图文件。图样只有一个来源（src/shared/robot-icon.mjs），这里把它栅格化成：
//   build/icon.ico           窗口 / 任务栏图标：16、24、32 用简笔画法（头 + 眼睛），48–256 用完整画法
//   build/icon.png           512，留作打包或文档用
//   build/tray-icon.png      托盘图标 16px，以及 @1.5x / @2x / @3x / @4x
// 栅格化用的是 Electron 自带的渲染引擎（没有别的图形库可用），所以要用 Electron 来跑：
//   corepack pnpm icons                           生成到 build/
//   corepack pnpm icons -- --preview <目录>       另外把每个尺寸放大 8 倍存一张，方便看小尺寸下糊不糊
// 改了图样之后重新跑一次，生成的文件要随代码一起提交（程序运行时直接读这些文件）。
import { app, BrowserWindow, nativeImage } from 'electron'
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { robotIconSvg } from '../src/shared/robot-icon.mjs'

const HERE = dirname(fileURLToPath(import.meta.url))
/** 输出目录。生成的文件程序运行时要读，所以随代码一起提交 */
const outDir = join(HERE, '..', 'build')
const args = process.argv.slice(2)
const previewFlag = args.indexOf('--preview')
/** --preview <目录>：另外把每个尺寸放大 8 倍存一张，方便看小尺寸下糊不糊（相对路径按 client/ 解析） */
const previewDir = previewFlag >= 0 ? resolve(HERE, '..', args[previewFlag + 1] ?? '.icon-preview') : null

/** 窗口 / 任务栏图标：小尺寸细节看不清，只留头和眼睛 */
const ICO_SIZES = [16, 24, 32, 48, 64, 128, 256]
const icoVariant = (size) => (size < 48 ? 'compact' : 'full')
/** 托盘图标：16px 为基准，高分辨率屏幕按倍数取 */
const TRAY_SIZES = [
  [16, ''],
  [24, '@1.5x'],
  [32, '@2x'],
  [48, '@3x'],
  [64, '@4x']
]
const TRAY_INSET = 18 // 256 坐标系里离边缘的距离：16px 下约 1px，图标不贴着托盘格子的边

/** 写文件并打印一行（file 是绝对路径） */
function writeFile(file, buffer) {
  mkdirSync(dirname(file), { recursive: true })
  writeFileSync(file, buffer)
  console.log(`  ${relative(HERE, file)}  ${buffer.length} 字节`)
}

/** 栅格化用的离屏窗口。全程只用这一个：连续地建窗口、销窗口，第二个开始加载页面会失败（ERR_FAILED） */
let canvas = null
const sleep = (ms) => new Promise((done) => setTimeout(done, ms))

/** 正中间那个像素的透明度：0 说明这一帧还是空的（离屏窗口刚加载完时先给一帧空白） */
function centerAlpha(image) {
  const { width } = image.getSize()
  const center = Math.floor(width / 2)
  return image.toBitmap()[(center * width + center) * 4 + 3] // BGRA：每像素 4 字节，取 A
}

/** 把 SVG 画成 size×size 的位图 */
async function render(svg, size) {
  if (!canvas) {
    canvas = new BrowserWindow({
      width: 512,
      height: 512,
      show: false,
      frame: false,
      transparent: true,
      hasShadow: false,
      webPreferences: { offscreen: true }
    })
  }
  // svg 默认是行内元素，会跟着文字基线摆放（16px 时整体下移 3px）：改成块级，左上角才会对齐页面原点
  const html = `<!doctype html><html><body style="margin:0;background:transparent;overflow:hidden">${svg.replace('<svg ', '<svg style="display:block" ')}</body></html>`
  const url = `data:text/html;charset=utf-8,${encodeURIComponent(html)}`
  let lastError = null
  for (let attempt = 0; attempt < 8; attempt++) {
    try {
      await canvas.loadURL(url)
    } catch (error) {
      lastError = error // 偶发的加载失败：等一下重来
      await sleep(400)
      continue
    }
    for (let frame = 0; frame < 8; frame++) {
      await sleep(150)
      // 窗口有最小尺寸，缩不到 16px：画布固定 512，只截左上角的目标区域
      const image = await canvas.webContents.capturePage({ x: 0, y: 0, width: size, height: size })
      if (!image.isEmpty() && centerAlpha(image) === 255) return normalize(image, size)
    }
  }
  throw new Error(`${size}px：没画出来${lastError ? `（${lastError.message}）` : ''}`)
}

function normalize(image, size) {
  // 离屏窗口按屏幕缩放比例出图：统一缩回目标尺寸
  if (image.getSize().width !== size) image = image.resize({ width: size, height: size })
  const corner = image.toBitmap()[3] // 左上角像素的 A
  // 圆角外要是透明的（小尺寸下圆角的抗锯齿会给四角留下一点点 alpha，所以不是严格等于 0）
  if (corner > 16) throw new Error(`${size}px：左上角像素不透明（alpha=${corner}），圆角外露出了背景`)
  // 图形必须摆正：上下、左右的留白要一样。曾经 svg 按行内元素排在文字基线上，16px 的图标整体下移了 3px 而没人发现
  const gap = transparentMargin(image)
  if (Math.abs(gap.top - gap.bottom) > 1 || Math.abs(gap.left - gap.right) > 1) {
    throw new Error(`${size}px：图形没有摆正（上 ${gap.top} / 下 ${gap.bottom} / 左 ${gap.left} / 右 ${gap.right} 行透明）`)
  }
  return image
}

/** 四边各有几行 / 列是完全透明的（alpha ≤ 16，和圆角抗锯齿留下的那一点点算作透明） */
function transparentMargin(image) {
  const { width, height } = image.getSize()
  const bitmap = image.toBitmap()
  const solid = (x, y) => bitmap[(y * width + x) * 4 + 3] > 16
  let top = 0
  let bottom = 0
  let left = 0
  let right = 0
  while (top < height && !Array.from({ length: width }, (_, x) => solid(x, top)).some(Boolean)) top += 1
  while (bottom < height - top && !Array.from({ length: width }, (_, x) => solid(x, height - 1 - bottom)).some(Boolean)) bottom += 1
  while (left < width && !Array.from({ length: height }, (_, y) => solid(left, y)).some(Boolean)) left += 1
  while (right < width - left && !Array.from({ length: height }, (_, y) => solid(width - 1 - right, y)).some(Boolean)) right += 1
  return { top, bottom, left, right }
}

/** 放大 factor 倍（直接复制像素，不做插值）：看来 16px / 32px 下到底糊不糊 */
function enlarge(image, factor) {
  const { width, height } = image.getSize()
  const src = image.toBitmap()
  const row = width * 4
  const out = Buffer.alloc(width * factor * height * factor * 4)
  const pixel = (x, y) => src.subarray(y * row + x * 4, y * row + x * 4 + 4)
  for (let y = 0; y < height; y++) {
    for (let line = 0; line < factor; line++) {
      const target = ((y * factor + line) * width * factor * 4)
      for (let x = 0; x < width; x++) {
        for (let copy = 0; copy < factor; copy++) out.set(pixel(x, y), target + (x * factor + copy) * 4)
      }
    }
  }
  return nativeImage.createFromBitmap(out, { width: width * factor, height: height * factor })
}

/** 把若干 PNG 打包成 .ico（每个尺寸直接放 PNG，Windows Vista 起支持） */
function buildIco(pngs) {
  const header = Buffer.alloc(6)
  header.writeUInt16LE(0, 0) // 保留
  header.writeUInt16LE(1, 2) // 类型：图标
  header.writeUInt16LE(pngs.length, 4)
  const entries = Buffer.alloc(16 * pngs.length)
  let offset = header.length + entries.length
  pngs.forEach(({ size, png }, index) => {
    const entry = entries.subarray(index * 16, index * 16 + 16)
    entry.writeUInt8(size === 256 ? 0 : size, 0) // 256 用 0 表示
    entry.writeUInt8(size === 256 ? 0 : size, 1)
    entry.writeUInt8(0, 2) // 调色板：不用
    entry.writeUInt8(0, 3) // 保留
    entry.writeUInt16LE(1, 4) // 平面数
    entry.writeUInt16LE(32, 6) // 位深
    entry.writeUInt32LE(png.length, 8)
    entry.writeUInt32LE(offset, 12)
    offset += png.length
  })
  return Buffer.concat([header, entries, ...pngs.map(({ png }) => png)])
}

async function main() {
  console.log(`图标图样：机器人简约风；输出到 ${outDir}`)
  const ico = []
  for (const size of ICO_SIZES) {
    const image = await render(robotIconSvg({ variant: icoVariant(size), size }), size)
    ico.push({ size, png: image.toPNG() })
    if (previewDir) writeFile(join(previewDir, `icon-${size}.png`), enlarge(image, size <= 32 ? 8 : 2).toPNG())
  }
  writeFile(join(outDir, 'icon.ico'), buildIco(ico))
  writeFile(join(outDir, 'icon.png'), (await render(robotIconSvg({ variant: 'full', size: 512 }), 512)).toPNG())
  for (const [size, suffix] of TRAY_SIZES) {
    const image = await render(robotIconSvg({ variant: 'compact', size, inset: TRAY_INSET }), size)
    writeFile(join(outDir, `tray-icon${suffix}.png`), image.toPNG())
    if (previewDir) writeFile(join(previewDir, `tray-${size}.png`), enlarge(image, 8).toPNG())
  }
  canvas?.destroy()
}

// 这是一个独立的小工具进程：数据目录指到系统临时目录里新开的一个目录，
// 既不碰用户正在用的客户端的数据目录，也不在仓库里留东西
app.setPath('userData', mkdtempSync(join(tmpdir(), 'wxhook-icons-')))
app
  .whenReady()
  .then(main)
  .then(
    () => app.exit(0),
    (error) => {
      console.error('生成失败：', error instanceof Error ? error.message : error)
      app.exit(1)
    }
  )
