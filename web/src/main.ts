import { createApp } from 'vue'
import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'
import App from './App.vue'

import Login from './pages/Login.vue'
import Dashboard from './pages/Dashboard.vue'
import Files from './pages/Files.vue'
import Subscribe from './pages/Subscribe.vue'
import History from './pages/History.vue'
import Settings from './pages/Settings.vue'
import Discover from './pages/Discover.vue'
import Calendar from './pages/Calendar.vue'
import MediaDetail from './pages/MediaDetail.vue'

function redirectLegacySearch(to: RouteLocationNormalized) {
  const kw = String(to.query.kw || to.query.title || '').trim()
  const mode = to.query.mode === 'pansou' ? 'pansou' : ''
  if (mode === 'pansou' && !kw) return { path: '/discover', query: { tab: 'pansou' } }
  if (kw) return { path: '/discover', query: mode ? { kw, mode } : { kw } }
  return { path: '/discover' }
}

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: Login, meta: { public: true } },
    { path: '/', redirect: '/dashboard' },
    { path: '/dashboard', component: Dashboard },
    { path: '/media', component: MediaDetail },
    { path: '/discover', component: Discover },
    { path: '/ranking', redirect: (to) => ({ path: '/discover', query: { ...to.query } }) },
    { path: '/search', redirect: redirectLegacySearch },
    { path: '/browse/media/search', redirect: redirectLegacySearch },
    { path: '/organize', redirect: '/files' },
    { path: '/files', component: Files },
    { path: '/subscribe', component: Subscribe },
    { path: '/calendar', component: Calendar },
    { path: '/history', component: History },
    { path: '/settings', component: Settings },
    { path: '/users', redirect: { path: '/settings', query: { tab: 'users' } } }
  ]
})

router.beforeEach((to) => {
  const token = localStorage.getItem('cp_token')
  if (!to.meta.public && !token) return '/login'
  if (to.path === '/login' && token) return '/dashboard'
  return true
})

createApp(App).use(router).mount('#app')
