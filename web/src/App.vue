<template>
  <n-config-provider :theme-overrides="overrides">
    <n-message-provider>
      <n-dialog-provider>
        <router-view v-if="$route.path === '/login'" />
        <div v-else class="mp-shell">
          <!-- Left Sidebar -->
          <aside class="mp-sider">
            <div class="mp-brand" @click="go('/dashboard')">
              <img :src="brandLogo" alt="CloudPilot" class="mp-brand-logo" />
              <span class="mp-brand-name">CloudPilot</span>
            </div>

            <nav class="mp-nav">
              <template v-for="(grp, gi) in navGroups" :key="gi">
                <div v-if="grp.title" class="mp-nav-section">
                  <span>{{ grp.title }}</span>
                </div>
                <button
                  v-for="item in grp.items"
                  :key="item.key"
                  type="button"
                  class="mp-nav-item"
                  :class="{ 'is-active': isActive(item) }"
                  @click="go(item.to)"
                >
                  <span class="mp-nav-icon" v-html="item.icon"></span>
                  <span class="mp-nav-label">{{ item.label }}</span>
                </button>
              </template>
            </nav>
          </aside>

          <!-- Main Area -->
          <div class="mp-main">
            <!-- Top Floating Search & Action Bar -->
            <header class="mp-topbar" :class="{ 'with-subtabs': $route.path === '/discover' }">
              <div class="mp-topbar-row">
                <div class="mp-search-box" @click="focusSearch">
                  <svg class="mp-search-icon" viewBox="0 0 24 24" width="18" height="18">
                    <path fill="currentColor" d="M9.5 3A6.5 6.5 0 0 1 16 9.5c0 1.61-.59 3.09-1.56 4.23l.27.27h.79l5 5l-1.5 1.5l-5-5v-.79l-.27-.27A6.516 6.516 0 0 1 9.5 16A6.5 6.5 0 0 1 3 9.5A6.5 6.5 0 0 1 9.5 3m0 2C7 5 5 7 5 9.5S7 14 9.5 14S14 12 14 9.5S12 5 9.5 5Z"/>
                  </svg>
                  <input
                    ref="searchInput"
                    v-model="searchKw"
                    type="text"
                    placeholder="搜索电影、剧集、网盘资源..."
                    @keyup.enter="submitSearch"
                  />
                  <button
                    v-if="searchKw"
                    type="button"
                    class="mp-search-clear"
                    title="清除搜索"
                    @click.stop="clearGlobalSearch"
                  >
                    <svg viewBox="0 0 24 24" width="14" height="14">
                      <path fill="currentColor" d="M19 6.41L17.59 5L12 10.59L6.41 5L5 6.41L10.59 12L5 17.59L6.41 19L12 13.41L17.59 19L19 17.59L13.41 12L19 6.41Z"/>
                    </svg>
                  </button>
                  <kbd class="mp-kbd">⌘+K</kbd>
                </div>

                <div class="mp-top-actions">
                  <n-dropdown
                    trigger="click"
                    placement="bottom-end"
                    :options="userMenuOptions"
                    @select="onUserMenuSelect"
                  >
                    <button type="button" class="mp-user-trigger" title="账号与安全菜单">
                      <span class="mp-avatar-wrap">
                        <img src="/avatar.png" alt="avatar" class="mp-avatar" />
                        <span class="mp-avatar-dot" :class="{ online: quarkOk }"></span>
                      </span>
                      <span class="mp-user-trigger-name">{{ currentUser?.display_name || currentUser?.username || '账号' }}</span>
                      <svg class="mp-user-chevron" viewBox="0 0 24 24" width="15" height="15">
                        <path fill="currentColor" d="M7.41 8.58L12 13.17l4.59-4.59L18 10l-6 6l-6-6l1.41-1.42Z"/>
                      </svg>
                    </button>
                  </n-dropdown>
                </div>
              </div>

              <!-- Sub-navigation tabs inside topbar on Discover (/discover) page -->
              <div v-if="$route.path === '/discover'" class="mp-topbar-subtabs">
                <button
                  v-for="tab in discoverTabs"
                  :key="tab.key"
                  type="button"
                  class="mp-subtab-btn"
                  :class="{ active: activeDiscoverTab === tab.key }"
                  @click="selectDiscoverTab(tab.key)"
                >
                  <span class="mp-subtab-icon" v-html="tab.icon"></span>
                  <span>{{ tab.label }}</span>
                </button>
              </div>
            </header>

            <!-- Page Content -->
            <main class="mp-content">
              <router-view />
            </main>
          </div>

          <!-- Floating Bottom-Right Grid Button -->
          <button class="mp-fab" title="快捷菜单 / 刷新" @click="go('/dashboard')">
            <svg viewBox="0 0 24 24" width="22" height="22">
              <path fill="currentColor" d="M16 20h4v-4h-4m0-2h4v-4h-4m-6-2h4V4h-4m6 4h4V4h-4m-6 6h4v-4h-4m-6 4h4v-4H4m0 10h4v-4H4m6 4h4v-4h-4M4 8h4V4H4v4Z"/>
            </svg>
          </button>
        </div>
      </n-dialog-provider>
    </n-message-provider>
  </n-config-provider>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NConfigProvider, NMessageProvider, NDialogProvider, NDropdown, type DropdownOption } from 'naive-ui'
import { api, clearToken, token, type UserAccount } from './api'
import { getDiscoverSearchKw } from './discoverQuery'
import brandLogo from './assets/cloudpilot-logo.svg'

const quarkOk = ref(true)
const currentUser = ref<UserAccount | null>(null)
const searchKw = ref('')
const searchInput = ref<HTMLInputElement | null>(null)
const route = useRoute()
const router = useRouter()

const discoverTabs = [
  {
    key: 'recommend',
    label: '推荐',
    icon: `<svg viewBox="0 0 24 24" width="16" height="16"><path fill="currentColor" d="m12 15.39l-3.76 2.27l.99-4.28l-3.32-2.88l4.38-.37L12 6.09l1.71 4.04l4.38.37l-3.32 2.88l.99 4.28M22 9.24l-7.19-.61L12 2L9.19 8.63L2 9.24l5.45 4.73L5.82 21L12 17.27L18.18 21l-1.64-7.03L22 9.24Z"/></svg>`
  },
  {
    key: 'explore',
    label: '探索',
    icon: `<svg viewBox="0 0 24 24" width="16" height="16"><path fill="currentColor" d="m7 17l3.2-6.8L17 7l-3.2 6.8L7 17m5-5.9a.9.9 0 0 0-.9.9a.9.9 0 0 0 .9.9a.9.9 0 0 0 .9-.9a.9.9 0 0 0-.9-.9M12 2a10 10 0 0 1 10 10a10 10 0 0 1-10 10A10 10 0 0 1 2 12A10 10 0 0 1 12 2m0 2a8 8 0 0 0-8 8a8 8 0 0 0 8 8a8 8 0 0 0 8-8a8 8 0 0 0-8-8Z"/></svg>`
  },
  {
    key: 'pansou',
    label: '网盘直搜',
    icon: `<svg viewBox="0 0 24 24" width="16" height="16"><path fill="currentColor" d="M19.35 10.04A7.49 7.49 0 0 0 12 4C9.11 4 6.6 5.64 5.35 8.04A5.994 5.994 0 0 0 0 14c0 3.31 2.69 6 6 6h13c2.76 0 5-2.24 5-5c0-2.64-2.05-4.78-4.65-4.96M19 18H6c-2.21 0-4-1.79-4-4c0-2.05 1.53-3.76 3.56-3.97l1.07-.11l.5-.95A5.469 5.469 0 0 1 12 6c2.62 0 4.88 1.86 5.39 4.43l.3 1.5l1.53.11A2.98 2.98 0 0 1 22 15c0 1.65-1.35 3-3 3Z"/></svg>`
  }
]

const discoverSearchKw = computed(() => (route.path === '/discover' ? getDiscoverSearchKw(route.query) : ''))

const activeDiscoverTab = computed(() => {
  const tab = String(route.query.tab || '')
  if (tab === 'pansou') return 'pansou'
  if (discoverSearchKw.value) return ''
  if (tab === 'explore') return 'explore'
  return 'recommend'
})

function selectDiscoverTab(key: string) {
  if (key === 'pansou') {
    const kw = String(discoverSearchKw.value || searchKw.value || '').trim()
    router.push({ path: '/discover', query: kw ? { tab: 'pansou', kw } : { tab: 'pansou' } })
    return
  }
  searchKw.value = ''
  router.push({ path: '/discover', query: key === 'explore' ? { tab: 'explore' } : {} })
}

const overrides = {
  common: {
    primaryColor: '#3b63f6',
    primaryColorHover: '#6082fa',
    primaryColorPressed: '#2546d4',
    primaryColorSuppl: '#3b63f6',
    borderRadius: '10px',
    bodyColor: '#f4f6fc',
    cardColor: '#ffffff',
    textColorBase: '#1e293b',
    textColor1: '#1e293b',
    textColor2: '#475569',
    textColor3: '#8a94a6'
  }
}

interface NavItem {
  key: string
  label: string
  to: string
  matchPath: string
  matchQuery?: string
  icon: string
}

const navGroups: Array<{ title?: string; items: NavItem[] }> = [
  {
    items: [
      {
        key: 'dashboard',
        label: '仪表盘',
        to: '/dashboard',
        matchPath: '/dashboard',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="m12 5.69l5 4.5V18h-2v-6H9v6H7v-7.81l5-4.5M12 3L2 12h3v8h6v-6h2v6h6v-8h3L12 3Z"/></svg>`
      },
      {
        key: 'discover',
        label: '发现',
        to: '/discover',
        matchPath: '/discover',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="m7 17l3.2-6.8L17 7l-3.2 6.8L7 17m5-5.9a.9.9 0 0 0-.9.9a.9.9 0 0 0 .9.9a.9.9 0 0 0 .9-.9a.9.9 0 0 0-.9-.9M12 2a10 10 0 0 1 10 10a10 10 0 0 1-10 10A10 10 0 0 1 2 12A10 10 0 0 1 12 2m0 2a8 8 0 0 0-8 8a8 8 0 0 0 8 8a8 8 0 0 0 8-8a8 8 0 0 0-8-8Z"/></svg>`
      }
    ]
  },
  {
    title: '订阅',
    items: [
      {
        key: 'sub-movie',
        label: '电影',
        to: '/subscribe?type=movie',
        matchPath: '/subscribe',
        matchQuery: 'movie',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M18 4l2 3h-3l-2-3h-2l2 3h-3l-2-3H8l2 3H7L5 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V4h-4m2 14H4V9h16v9Z"/></svg>`
      },
      {
        key: 'sub-tv',
        label: '电视剧',
        to: '/subscribe?type=tv',
        matchPath: '/subscribe',
        matchQuery: 'tv',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M21 3H3c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h5v2h8v-2h5c1.1 0 1.99-.9 1.99-2L23 5c0-1.1-.9-2-2-2m0 14H3V5h18v12Z"/></svg>`
      },
      {
        key: 'calendar',
        label: '日历',
        to: '/calendar',
        matchPath: '/calendar',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M19 4h-1V2h-2v2H8V2H6v2H5c-1.11 0-1.99.9-1.99 2L3 20a2 2 0 0 0 2 2h14c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2m0 16H5V10h14v10m0-12H5V6h14v2m-7 5h5v5h-5v-5Z"/></svg>`
      }
    ]
  },
  {
    title: '整理',
    items: [
      {
        key: 'history',
        label: '转存历史',
        to: '/history',
        matchPath: '/history',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M5 20h14v-2H5m14-9h-4V3H9v6H5l7 7l7-7Z"/></svg>`
      },
      {
        key: 'files',
        label: '文件管理',
        to: '/files',
        matchPath: '/files',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M4 6H2v14c0 1.1.9 2 2 2h14v-2H4V6m16-4h-8l-2-2H8c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2m0 14H8V4h1.17l2 2H20v10Z"/></svg>`
      }
    ]
  },
  {
    title: '系统',
    items: [
      {
        key: 'settings',
        label: '设定',
        to: '/settings',
        matchPath: '/settings',
        icon: `<svg viewBox="0 0 24 24" width="20" height="20"><path fill="currentColor" d="M12 15.5A3.5 3.5 0 0 1 8.5 12A3.5 3.5 0 0 1 12 8.5a3.5 3.5 0 0 1 3.5 3.5a3.5 3.5 0 0 1-3.5 3.5m7.43-2.53c.04-.32.07-.64.07-.97c0-.33-.03-.66-.07-1l2.11-1.63c.19-.15.24-.42.12-.64l-2-3.46c-.12-.22-.39-.31-.61-.22l-2.49 1c-.52-.39-1.06-.73-1.69-.98l-.37-2.65A.506.506 0 0 0 14 2h-4c-.25 0-.46.18-.5.42l-.37 2.65c-.63.25-1.17.59-1.69.98l-2.49-1c-.22-.09-.49 0-.61.22l-2 3.46c-.13.22-.07.49.12.64L4.57 11c-.04.34-.07.67-.07 1c0 .33.03.65.07.97l-2.11 1.66c-.19.15-.25.42-.12.64l2 3.46c.12.22.39.3.61.22l2.49-1.01c.52.4 1.06.74 1.69.99l.37 2.65c.04.24.25.42.5.42h4c.25 0 .46-.18.5-.42l.37-2.65c.63-.26 1.17-.59 1.69-.99l2.49 1.01c.22.08.49 0 .61-.22l2-3.46c.12-.22.07-.49-.12-.64l-2.11-1.66Z"/></svg>`
      }
    ]
  }
]

const userMenuOptions = computed<DropdownOption[]>(() => {
  const u = currentUser.value
  const name = u?.display_name || u?.username || '当前用户'
  const roleLabel = u?.super_user ? '管理员' : '普通用户'
  const items: DropdownOption[] = [
    {
      key: 'header',
      label: u ? `${name} (@${u.username}) · ${roleLabel}` : '账号信息',
      disabled: true
    },
    { type: 'divider', key: 'd1' },
    {
      key: 'users',
      label: u?.super_user ? '用户管理与改密码' : '修改密码与资料'
    }
  ]
  if (u?.super_user) {
    items.push({ key: 'settings', label: '系统设定' })
  }
  items.push(
    { type: 'divider', key: 'd2' },
    { key: 'logout', label: '退出登录' }
  )
  return items
})

function onUserMenuSelect(key: string) {
  if (key === 'users') go('/settings?tab=users')
  else if (key === 'settings') go('/settings')
  else if (key === 'logout') logout()
}

function isActive(item: NavItem) {
  if (route.path !== item.matchPath) return false
  if (item.matchQuery) {
    const q = (route.query.type as string) || 'movie'
    return q === item.matchQuery
  }
  return true
}

function go(to: string) {
  if (to !== route.fullPath) router.push(to)
}

function focusSearch() {
  searchInput.value?.focus()
}

function submitSearch() {
  const q = searchKw.value.trim()
  if (q) {
    if (route.path === '/discover' && route.query.tab === 'pansou') {
      router.push({ path: '/discover', query: { tab: 'pansou', kw: q } })
    } else {
      router.push({ path: '/discover', query: { kw: q } })
    }
  } else {
    router.push('/discover')
  }
}

function clearGlobalSearch() {
  searchKw.value = ''
  if (route.path === '/discover' && discoverSearchKw.value) {
    const tab = route.query.tab === 'pansou' ? 'pansou' : ''
    router.push({ path: '/discover', query: tab ? { tab } : {} })
  }
  focusSearch()
}

function logout() {
  clearToken()
  currentUser.value = null
  router.push('/login')
}

function onKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    focusSearch()
  }
}

async function refreshUser() {
  if (!token() || route.path === '/login') {
    currentUser.value = null
    return
  }
  try {
    currentUser.value = await api.me()
  } catch { /* ignore */ }
}

async function refreshStatus() {
  if (!token() || route.path === '/login') return
  try {
    const d = await api.dashboard()
    quarkOk.value = Boolean(d.connections?.storage_ok ?? d.connections?.quark)
  } catch { /* ignore */ }
}

onMounted(() => {
  window.addEventListener('keydown', onKeydown)
  window.addEventListener('cp:user-updated', refreshUser)
  refreshUser()
  refreshStatus()
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('cp:user-updated', refreshUser)
})
watch(() => route.path, (path, prev) => {
  refreshStatus()
  if (path !== '/login' && (!currentUser.value || prev === '/login')) {
    refreshUser()
  }
})
watch(
  () => [route.path, route.query.kw, route.query.title, route.query.sec],
  () => {
    searchKw.value = discoverSearchKw.value
  },
  { immediate: true }
)
</script>

<style>
* {
  box-sizing: border-box;
}
html, body, #app {
  margin: 0;
  padding: 0;
  height: 100%;
  background: #f4f6fc;
  color: #1e293b;
  font-family: "Inter", -apple-system, BlinkMacSystemFont, "SF Pro SC", "PingFang SC", "Microsoft YaHei", sans-serif;
  -webkit-font-smoothing: antialiased;
}

.mp-shell {
  display: flex;
  height: 100vh;
  overflow: hidden;
  padding: 12px 16px 12px 12px;
  gap: 16px;
}

/* Left Sidebar */
.mp-sider {
  width: 214px;
  flex-shrink: 0;
  background: #ffffff;
  border-radius: 18px;
  box-shadow: 0 2px 14px rgba(34, 41, 47, 0.05);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 14px 0;
}

.mp-brand {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 20px 16px;
  cursor: pointer;
  user-select: none;
}

.mp-brand-logo {
  width: 32px;
  height: 32px;
  object-fit: contain;
  flex-shrink: 0;
}

.mp-brand-name {
  font-size: 19px;
  font-weight: 800;
  letter-spacing: -0.3px;
  line-height: 1;
  background: linear-gradient(135deg, #6082fa 0%, #2546d4 100%);
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
  color: #3b63f6;
}

.mp-nav {
  flex: 1;
  overflow-y: auto;
  padding-right: 12px;
  scrollbar-width: none;
}
.mp-nav::-webkit-scrollbar {
  display: none;
}

.mp-nav-section {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 14px 12px 6px 20px;
  color: #a0a3ab;
  font-size: 11.5px;
  font-weight: 500;
}
.mp-nav-section::after {
  content: "";
  flex: 1;
  height: 1px;
  background: #eceef4;
}

.mp-nav-item {
  width: 100%;
  border: 0;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 9.5px 16px 9.5px 20px;
  margin: 2px 0;
  border-radius: 0 999px 999px 0;
  color: #4b465c;
  font-size: 14px;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.16s ease, color 0.16s ease;
  text-align: left;
}
.mp-nav-item:hover {
  background: #f4f7ff;
  color: #0f172a;
}
.mp-nav-item.is-active {
  background: linear-gradient(90deg, #ebf0ff 0%, #ccd9ff 100%);
  color: #1e3496;
  font-weight: 600;
}
.mp-nav-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: inherit;
}

/* Main Area */
.mp-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

/* Topbar */
.mp-topbar {
  flex-shrink: 0;
  background: #ffffff;
  border-radius: 14px;
  box-shadow: 0 2px 12px rgba(34, 41, 47, 0.04);
  padding: 0 18px;
  display: flex;
  flex-direction: column;
  margin-bottom: 14px;
}

.mp-topbar-row {
  height: 54px;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mp-topbar-subtabs {
  display: flex;
  align-items: center;
  gap: 24px;
  height: 40px;
  padding: 0 4px;
}

.mp-subtab-btn {
  position: relative;
  height: 100%;
  border: 0;
  background: transparent;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 0 4px;
  font-size: 13.5px;
  font-weight: 500;
  color: #4b465c;
  cursor: pointer;
  transition: color 0.16s ease;
}

.mp-subtab-btn:hover {
  color: #3b63f6;
}

.mp-subtab-btn.active {
  color: #2546d4;
  font-weight: 600;
}

.mp-subtab-btn.active::after {
  content: "";
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 2.5px;
  border-radius: 3px 3px 0 0;
  background: #3b63f6;
}

.mp-subtab-icon {
  display: inline-flex;
  align-items: center;
}

.mp-search-box {
  display: flex;
  align-items: center;
  gap: 8px;
  background: #f4f6fc;
  border-radius: 999px;
  height: 36px;
  width: 280px;
  padding: 0 10px 0 14px;
  cursor: text;
}
.mp-search-icon {
  color: #6f6b7d;
  flex-shrink: 0;
}
.mp-search-box input {
  border: 0;
  outline: none;
  background: transparent;
  flex: 1;
  min-width: 0;
  font-size: 13px;
  color: #2e263d;
}
.mp-search-box input::placeholder {
  color: #8a8d93;
}
.mp-search-clear {
  border: 0;
  background: transparent;
  color: #8a8d93;
  padding: 2px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.mp-search-clear:hover {
  color: #2e263d;
  background: rgba(34, 41, 47, 0.08);
}
.mp-kbd {
  background: #ffffff;
  border: 1px solid #e4e6ef;
  border-radius: 6px;
  padding: 2px 6px;
  font-size: 11px;
  font-family: inherit;
  color: #6f6b7d;
  line-height: 1.1;
}

.mp-top-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.mp-user-trigger {
  border: 1px solid transparent;
  background: transparent;
  border-radius: 999px;
  padding: 3px 10px 3px 4px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  color: #334155;
  font: inherit;
  transition: background 0.16s ease, border-color 0.16s ease;
}
.mp-user-trigger:hover {
  background: #f4f7ff;
  border-color: #dbe5ff;
}
.mp-user-trigger-name {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  max-width: 110px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mp-user-chevron {
  color: #64748b;
  flex-shrink: 0;
}

.mp-avatar-wrap {
  position: relative;
  display: inline-flex;
}
.mp-avatar {
  width: 34px;
  height: 34px;
  border-radius: 50%;
  object-fit: cover;
  background: #ebf0ff;
}
.mp-avatar-dot {
  position: absolute;
  right: 0;
  bottom: 0;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #f59e0b;
  border: 2px solid #ffffff;
}
.mp-avatar-dot.online {
  background: #22c55e;
}

/* Content Scroll Area */
.mp-content {
  flex: 1;
  overflow-y: auto;
  overflow-x: hidden;
  padding-bottom: 28px;
  scrollbar-width: thin;
}

/* Floating Bottom-Right Grid Button */
.mp-fab {
  position: fixed;
  right: 22px;
  bottom: 22px;
  width: 44px;
  height: 44px;
  border-radius: 50%;
  border: 0;
  background: #3b63f6;
  color: #ffffff;
  box-shadow: 0 6px 20px rgba(59, 99, 246, 0.36);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  z-index: 50;
  transition: transform 0.18s ease, box-shadow 0.18s ease;
}
.mp-fab:hover {
  transform: translateY(-2px);
  box-shadow: 0 8px 24px rgba(59, 99, 246, 0.46);
}
</style>
