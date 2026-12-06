import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import ExhibitSwapView from '@/views/ExhibitSwapView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 展品调换专用工作台，必须在通配的 /:moduleKey 之前注册
    { path: '/exhibit-swap', name: 'exhibit-swap', component: ExhibitSwapView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
