import { resolve } from 'node:path'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vitest/config'

// 只测纯逻辑（输出解析、状态机、展示规则），不需要 DOM 环境；页面本身用真实窗口 + DOM 断言验收
export default defineConfig({
  resolve: {
    alias: {
      '@renderer': resolve('src/renderer/src'),
      '@shared': resolve('src/shared')
    }
  },
  plugins: [vue()],
  test: {
    environment: 'node',
    include: ['tests/**/*.test.ts']
  }
})
