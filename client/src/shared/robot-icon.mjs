/**
 * 程序图标的唯一来源：机器人简约风。
 *
 * 一块青绿色圆角方砖（品牌色，上浅下深）上是一个白色的机器人头：两只眼睛、一张小嘴、头顶一根天线。
 * 界面内显示（renderer 的 BrandMark.vue）和位图文件（scripts/make-icons.mjs 生成 build/icon.ico、托盘图标）都从这里取。
 *
 * 画布 256×256，形状都用整数坐标，改动后重新生成位图：corepack pnpm icons
 */

/** 品牌色：和界面主色一致（--primary #0F766E），方砖用它的深浅做渐变 */
export const TILE_TOP = '#16918A'
export const TILE_BOTTOM = '#0B625C'
/** 机器人头、天线 */
export const BODY = '#FFFFFF'
/** 眼睛、嘴：用品牌色，和方砖呼应 */
export const FACE = '#0F766E'

/** 图标尺寸（像素）。尺寸决定用哪种画法：小尺寸细节糊成一团，只留头和眼睛，并把眼睛放大 */
export const TILE = { canvas: 256, inset: 8, radius: 60 }

/**
 * 图标的 SVG。
 * variant：'full' 天线 + 头 + 眼睛 + 嘴（48px 及以上）；'compact' 头 + 眼睛（小尺寸、托盘、侧边栏）。
 * id：渐变的 id，同一页面里放多个图标时要各不相同。
 */
export function robotIconSvg(options = {}) {
  const { variant = 'full', size = TILE.canvas, inset = TILE.inset, radius = TILE.radius, id = 'wxhook-tile' } = options
  const side = TILE.canvas - inset * 2
  const full = variant === 'full'
  // 完整画法头顶有天线，头略靠下；简笔画法没有天线，头放大并居中（小尺寸下头太小就只剩一个白点）
  const head = full ? { x: 60, width: 136, height: 110, rx: 38, y: 88 } : { x: 44, width: 168, height: 128, rx: 42, y: 64 }
  const eye = full ? { r: 14, cy: 137, dx: 25 } : { r: 22, cy: 128, dx: 36 }
  const cx = TILE.canvas / 2
  const parts = [
    `<linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${TILE_TOP}"/><stop offset="1" stop-color="${TILE_BOTTOM}"/></linearGradient>`,
    `<rect x="${inset}" y="${inset}" width="${side}" height="${side}" rx="${Math.min(radius, side / 2)}" fill="url(#${id})"/>`,
    ...(full
      ? [
          `<path d="M${cx} 64V${head.y + 2}" stroke="${BODY}" stroke-width="13" stroke-linecap="round"/>`,
          `<circle cx="${cx}" cy="52" r="12" fill="${BODY}"/>`
        ]
      : []),
    `<rect x="${head.x}" y="${head.y}" width="${head.width}" height="${head.height}" rx="${head.rx}" fill="${BODY}"/>`,
    `<circle cx="${cx - eye.dx}" cy="${eye.cy}" r="${eye.r}" fill="${FACE}"/>`,
    `<circle cx="${cx + eye.dx}" cy="${eye.cy}" r="${eye.r}" fill="${FACE}"/>`
  ]
  if (full) {
    const mouth = { width: 38, height: 11 }
    parts.push(
      `<rect x="${cx - mouth.width / 2}" y="166" width="${mouth.width}" height="${mouth.height}" rx="${mouth.height / 2}" fill="${FACE}"/>`
    )
  }
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${TILE.canvas} ${TILE.canvas}" width="${size}" height="${size}" data-icon="robot" aria-hidden="true">` +
    `<defs>${parts[0]}</defs>${parts.slice(1).join('')}</svg>`
  )
}
