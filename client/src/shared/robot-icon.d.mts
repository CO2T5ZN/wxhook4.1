/** 程序图标的唯一来源（src/shared/robot-icon.mjs）的类型声明。 */
export const TILE_TOP: string
export const TILE_BOTTOM: string
export const BODY: string
export const FACE: string
export const TILE: { canvas: number; inset: number; radius: number }
export interface RobotIconOptions {
  /** 'full'：天线 + 头 + 眼睛 + 嘴；'compact'：头 + 眼睛 */
  variant?: 'full' | 'compact'
  /** SVG 的宽高（像素） */
  size?: number
  /** 方砖离画布边缘的距离 */
  inset?: number
  /** 方砖的圆角半径 */
  radius?: number
  /** 渐变的 id，同一页面里放多个图标时各不相同 */
  id?: string
}
export function robotIconSvg(options?: RobotIconOptions): string
