import { createRouter, createWebHashHistory } from 'vue-router'
import StartupView from '@renderer/views/StartupView.vue'

// hash 模式：打包后页面由 app:// 协议加载，没有服务器做路径回退
export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', name: 'startup', component: StartupView },
    {
      path: '/main',
      name: 'main',
      component: () => import('@renderer/views/MainLayout.vue'),
      children: [
        { path: '', redirect: '/main/messages' },
        { path: 'messages', name: 'messages', component: () => import('@renderer/views/MessagesView.vue') },
        { path: 'autoreply', name: 'autoreply', component: () => import('@renderer/views/AutoReplyView.vue') },
        { path: 'schedule', name: 'schedule', component: () => import('@renderer/views/ScheduleView.vue') },
        { path: 'settings', name: 'settings', component: () => import('@renderer/views/SettingsView.vue') }
      ]
    },
    { path: '/:pathMatch(.*)*', redirect: '/' }
  ]
})
