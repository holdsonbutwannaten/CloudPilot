<template>
  <div class="mp-dashboard">
    <!-- Row 1: Recommended Media Banner (Full width, 12 cols) -->
    <div class="mp-grid-row">
      <section class="mp-card mp-col-12 banner-card" @click="goBanner">
        <div
          class="banner-bg"
          :style="currentBanner.backdrop ? { backgroundImage: `url(${currentBanner.backdrop})` } : {}"
        ></div>
        <div class="banner-shade"></div>
        <div class="banner-topbar">
          <div class="banner-badge">
            <svg viewBox="0 0 24 24" width="18" height="18">
              <path fill="#6082fa" d="m19 1l-1.26 2.75L15 5l2.74 1.26L19 9l1.25-2.74L23 5l-2.75-1.25M9 4L6.5 9.5L1 12l5.5 2.5L9 20l2.5-5.5L17 12l-5.5-2.5M19 15l-1.26 2.74L15 19l2.74 1.25L19 23l1.25-2.75L23 19l-2.75-1.26"/>
            </svg>
            <span>推荐媒体</span>
          </div>
          <div class="banner-dots" v-if="banners.length > 1" @click.stop>
            <button
              v-for="(_, bi) in banners"
              :key="bi"
              type="button"
              class="banner-dot"
              :class="{ active: bi === bannerIdx }"
              @click="bannerIdx = bi"
            ></button>
          </div>
        </div>
        <div class="banner-content">
          <h2 class="banner-title">{{ currentBanner.title }}</h2>
          <div class="banner-meta">{{ currentBanner.meta }}</div>
          <p class="banner-overview">{{ currentBanner.overview }}</p>
        </div>
      </section>
    </div>

    <!-- Row 2: Storage (4 cols) + Media Statistics (8 cols) -->
    <div class="mp-grid-row">
      <!-- 存储空间 -->
      <section class="mp-card mp-col-4 storage-card">
        <div class="mp-card-header">
          <div class="storage-title-wrap">
            <h3 class="mp-card-title">存储空间</h3>
            <button
              v-if="primaryDriveLabel"
              type="button"
              class="primary-drive-pill"
              title="当前为主选网盘，点击前往「设定 → 连接」切换主盘"
              @click="router.push('/settings')"
            >
              <DriveLogo v-if="primaryDriveDriver" :driver="primaryDriveDriver" :size="15" :radius="4" />
              <span class="primary-drive-name">{{ primaryDriveLabel }}</span>
            </button>
          </div>
          <span v-if="syncing" class="sync-pill" title="正在后台拉取最新网盘数据">
            <span class="sync-dot"></span>
            正在更新
          </span>
          <button
            v-else-if="updatedAt"
            type="button"
            class="sync-meta-btn"
            title="点击立即刷新网盘数据"
            @click="load(true, true)"
          >
            更新于 {{ formatTimeAgo(updatedAt) }}
          </button>
        </div>
        <div class="storage-body">
          <div class="storage-main">
            <div class="storage-value">{{ s.available ? fmtSize(s.total || 0) : '—' }}</div>
            <div class="storage-meta">
              {{ s.available ? `已使用 ${(s.percent || 0).toFixed(1)}%` : (primaryDriveLabel ? '等待获取主盘容量' : '尚未接入主选网盘') }}
            </div>
            <div class="storage-bar-track">
              <div class="storage-bar-fill" :style="{ width: Math.min(100, s.available ? (s.percent || 0) : 0) + '%' }"></div>
            </div>
            <div class="storage-caption">
              <template v-if="s.available">
                可用 {{ fmtSize(s.free || 0) }} / 总容量 {{ fmtSize(s.total || 0) }}
              </template>
              <template v-else>
                {{ s.error || '前往「设定 → 连接」接入网盘并设为主盘' }}
              </template>
            </div>
          </div>
          <img src="/storage.png" alt="storage" class="storage-illustration" />
        </div>
      </section>

      <!-- 媒体统计 -->
      <section class="mp-card mp-col-8 media-stat-card">
        <div class="mp-card-header">
          <h3 class="mp-card-title">媒体统计</h3>
        </div>
        <div class="media-stat-grid">
          <div v-for="st in statItems" :key="st.label" class="media-stat-item">
            <div class="media-stat-icon" :style="{ background: st.bg }">
              <span v-html="st.icon"></span>
            </div>
            <div class="media-stat-copy">
              <span class="media-stat-label">{{ st.label }}</span>
              <strong class="media-stat-num">{{ st.value }}</strong>
              <span class="media-stat-add">+{{ st.added }} 本月新增</span>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- Row 3: 近期整理 (6 cols) + 近期转存 (6 cols), 50/50 split -->
    <div class="mp-grid-row">
      <!-- 近期整理 -->
      <section class="mp-card mp-col-6 recent-card">
        <div class="mp-card-header">
          <h3 class="mp-card-title">近期整理</h3>
          <button type="button" class="mp-pill-btn" @click="router.push('/files')">查看全部</button>
        </div>
        <div class="recent-list">
          <div
            v-for="(item, idx) in recentList"
            :key="item.path || idx"
            class="recent-row"
            @click="openPath(item)"
          >
            <div class="recent-info">
              <div class="recent-title" :title="item.title">{{ item.title }}</div>
              <div class="recent-sub" :title="item.subtitle">{{ item.subtitle }}</div>
            </div>
            <div class="recent-right">
              <span class="recent-time">{{ item.ts ? formatTimeAgo(item.ts) : item.time_ago }}</span>
              <svg class="recent-status-icon" viewBox="0 0 24 24" width="16" height="16">
                <path fill="#16a34a" d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10s10-4.5 10-10S17.5 2 12 2m-2 15l-5-5l1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9Z"/>
              </svg>
            </div>
          </div>
          <div v-if="!recentList.length" class="empty-placeholder">
            {{ dashLoading || syncing ? '正在拉取网盘数据...' : '暂无整理记录' }}
          </div>
        </div>
      </section>

      <!-- 近期转存 -->
      <section class="mp-card mp-col-6 recent-card">
        <div class="mp-card-header">
          <h3 class="mp-card-title">近期转存</h3>
          <button type="button" class="mp-pill-btn" @click="router.push('/history')">查看全部</button>
        </div>
        <div class="recent-list">
          <div
            v-for="item in recentTransfers"
            :key="item.id"
            class="recent-row"
            @click="router.push('/history')"
          >
            <div class="recent-info">
              <div class="recent-title" :title="item.title || item.url">{{ item.title || item.url }}</div>
              <div class="recent-sub" :title="transferSubtitle(item)">{{ transferSubtitle(item) }}</div>
            </div>
            <div class="recent-right">
              <span class="recent-time">{{ formatTimeAgo(item.created) }}</span>
              <svg
                v-if="item.status === 'success'"
                class="recent-status-icon"
                viewBox="0 0 24 24"
                width="16"
                height="16"
                role="img"
                aria-label="成功"
              >
                <title>成功</title>
                <path fill="#16a34a" d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10s10-4.5 10-10S17.5 2 12 2m-2 15l-5-5l1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9Z"/>
              </svg>
              <svg
                v-else-if="item.status === 'existing'"
                class="recent-status-icon"
                viewBox="0 0 24 24"
                width="16"
                height="16"
                role="img"
                aria-label="已在网盘"
              >
                <title>已在网盘</title>
                <path fill="#2546d4" d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10s10-4.5 10-10S17.5 2 12 2m1 15h-2v-6h2v6m0-8h-2V7h2v2Z"/>
              </svg>
              <svg
                v-else-if="item.status === 'failed'"
                class="recent-status-icon"
                viewBox="0 0 24 24"
                width="16"
                height="16"
                role="img"
                aria-label="失败"
              >
                <title>失败</title>
                <path fill="#ef4444" d="M12 2C6.47 2 2 6.47 2 12s4.47 10 10 10s10-4.47 10-10S17.53 2 12 2m5 13.59L15.59 17L12 13.41L8.41 17L7 15.59L10.59 12L7 8.41L8.41 7L12 10.59L15.59 7L17 8.41L13.41 12L17 15.59Z"/>
              </svg>
              <svg
                v-else
                class="recent-status-icon"
                viewBox="0 0 24 24"
                width="16"
                height="16"
                role="img"
                aria-label="进行中"
              >
                <title>进行中</title>
                <path fill="#f59e0b" d="M12 20a8 8 0 0 0 8-8a8 8 0 0 0-8-8a8 8 0 0 0-8 8a8 8 0 0 0 8 8m0-18a10 10 0 0 1 10 10a10 10 0 0 1-10 10C6.47 22 2 17.5 2 12A10 10 0 0 1 12 2m.5 5v5.25l4.5 2.67l-.75 1.23L11 13V7h1.5Z"/>
              </svg>
            </div>
          </div>
          <div v-if="!recentTransfers.length" class="empty-placeholder">
            {{ transferLoading ? '加载中...' : '暂无转存记录' }}
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api, fmtSize, type TransferHistoryItem } from '../api'
import DriveLogo from '../components/DriveLogo.vue'

const SNAPSHOT_KEY = 'cp_dashboard_snapshot_v1'

interface DashboardSnapshot {
  storage?: any
  media?: any
  recentTransfers?: TransferHistoryItem[]
  banners?: any[]
  updated_at?: number
}

const router = useRouter()

const s = reactive<any>({
  available: false,
  total: 0,
  used: 0,
  free: 0,
  percent: 0
})

const media = reactive<any>({
  movie: 0,
  tv: 0,
  episode: 0,
  music: 0,
  movie_new: 0,
  tv_new: 0,
  episode_new: 0,
  music_new: 0,
  recent: [],
  recent_imports: []
})

const dashLoading = ref(true)
const transferLoading = ref(true)
const syncing = ref(false)
const updatedAt = ref<number>(0)
const nowSec = ref<number>(Math.floor(Date.now() / 1000))
const recentTransfers = ref<TransferHistoryItem[]>([])

// Banner Carousel
const banners = ref<any[]>([
  {
    title: '沙丘2 (2024)',
    meta: '2024 · 电影 · 科幻 / 冒险',
    overview: '保罗·厄崔迪与契妮和弗雷曼人联手，对毁灭他家族的阴谋者展开报复。面对一生挚爱与已知宇宙命运之间的抉择，他努力阻止只有他能预见的可怕未来。',
    backdrop: 'https://image.tmdb.org/t/p/w1280/xOMo8BRK7PfcJv9JCnx7s5hj0PX.jpg'
  },
  {
    title: '三体 (2023)',
    meta: '2023 · 电视剧 · 剧情 / 科幻 / 悬疑',
    overview: '2007年，地球基础科学出现了异常的扰动，纳米科学家汪淼被警官史强带到联合作战中心，潜入名为“科学边界”的组织协助调查。',
    backdrop: 'https://image.tmdb.org/t/p/w1280/uDgy6hyPd82kOHh6I95FLtLnj6p.jpg'
  }
])
const bannerIdx = ref(0)
const currentBanner = computed(() => banners.value[bannerIdx.value] || banners.value[0])

function readLocalSnapshot(): DashboardSnapshot | null {
  try {
    const raw = localStorage.getItem(SNAPSHOT_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw)
    return parsed && typeof parsed === 'object' ? parsed : null
  } catch {
    return null
  }
}

function saveLocalSnapshot() {
  try {
    const prev = readLocalSnapshot() || {}
    const next: DashboardSnapshot = {
      ...prev,
      storage: s.available ? { ...s } : prev.storage,
      media: updatedAt.value || media.movie || media.tv || media.episode || media.recent_imports?.length
        ? { ...media, recent_imports: [...(media.recent_imports || [])] }
        : prev.media,
      recentTransfers: recentTransfers.value.length ? recentTransfers.value : prev.recentTransfers,
      banners: banners.value.length ? banners.value : prev.banners,
      updated_at: updatedAt.value || prev.updated_at || 0
    }
    localStorage.setItem(SNAPSHOT_KEY, JSON.stringify(next))
  } catch { /* ignore quota/storage errors */ }
}

// Hydrate synchronously from last local snapshot for 0ms instant first paint
const initialSnapshot = readLocalSnapshot()
if (initialSnapshot) {
  if (initialSnapshot.storage && initialSnapshot.storage.available) {
    Object.assign(s, initialSnapshot.storage)
  }
  if (initialSnapshot.media) {
    Object.assign(media, initialSnapshot.media)
    dashLoading.value = false
  }
  if (Array.isArray(initialSnapshot.recentTransfers) && initialSnapshot.recentTransfers.length) {
    recentTransfers.value = initialSnapshot.recentTransfers
    transferLoading.value = false
  }
  if (Array.isArray(initialSnapshot.banners) && initialSnapshot.banners.length) {
    banners.value = initialSnapshot.banners
  }
  if (typeof initialSnapshot.updated_at === 'number' && initialSnapshot.updated_at > 0) {
    updatedAt.value = initialSnapshot.updated_at
  }
}

const statItems = computed(() => [
  {
    label: '电影',
    value: media.movie || 0,
    added: media.movie_new ?? 0,
    bg: '#3b63f6',
    icon: `<svg viewBox="0 0 24 24" width="22" height="22"><path fill="#fff" d="M12 2a10 10 0 0 0-10 10a10 10 0 0 0 10 10c1.38 0 2.69-.28 3.89-.78l1.82 1.82l1.41-1.41l-3.09-3.09A9.96 9.96 0 0 0 22 12A10 10 0 0 0 12 2m0 4a2 2 0 0 1 2 2a2 2 0 0 1-2 2a2 2 0 0 1-2-2a2 2 0 0 1 2-2M8 9a2 2 0 0 1 2 2a2 2 0 0 1-2 2a2 2 0 0 1-2-2a2 2 0 0 1 2-2m8 0a2 2 0 0 1 2 2a2 2 0 0 1-2 2a2 2 0 0 1-2-2a2 2 0 0 1 2-2m-4 4a1 1 0 0 1 1 1a1 1 0 0 1-1 1a1 1 0 0 1-1-1a1 1 0 0 1 1-1m0 2a2 2 0 0 1 2 2a2 2 0 0 1-2 2a2 2 0 0 1-2-2a2 2 0 0 1 2-2Z"/></svg>`
  },
  {
    label: '电视剧',
    value: media.tv || 0,
    added: media.tv_new ?? 0,
    bg: '#22c55e',
    icon: `<svg viewBox="0 0 24 24" width="22" height="22"><path fill="#fff" d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2M9.5 14.5h-1v-3h-2v3h-1V9h5v1.5h-1v4m6.2 0h-1.4L12.5 9H14l1 3.7L16 9h1.5l-1.8 5.5Z"/></svg>`
  },
  {
    label: '剧集',
    value: media.episode || 0,
    added: media.episode_new ?? 0,
    bg: '#f59e0b',
    icon: `<svg viewBox="0 0 24 24" width="22" height="22"><path fill="#fff" d="M8.16 3L6.75 4.41L9.34 7H4c-1.1 0-2 .9-2 2v10c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V9c0-1.1-.9-2-2-2h-5.34l2.59-2.59L15.84 3L12 6.84L8.16 3M4 9h12v10H4V9m15 0a1 1 0 0 1 1 1a1 1 0 0 1-1 1a1 1 0 0 1-1-1a1 1 0 0 1 1-1m0 4a1 1 0 0 1 1 1a1 1 0 0 1-1 1a1 1 0 0 1-1-1a1 1 0 0 1 1-1Z"/></svg>`
  }
])

const recentList = computed(() => media.recent_imports || [])

function sourceLabel(source?: string) {
  if (source === 'subscribe') return '订阅转存'
  if (source === 'manual') return '手动转存'
  return source || '转存'
}

function transferSubtitle(item: TransferHistoryItem) {
  const parts: string[] = [sourceLabel(item.source)]
  if (item.resolution && item.resolution > 0) {
    parts.push(item.resolution >= 2160 ? '4K' : `${item.resolution}p`)
  }
  if (item.action === 'upgrade') {
    parts.push('升级替换')
  }
  if (item.filename) {
    parts.push(item.filename)
  } else if (item.errmsg) {
    parts.push(item.errmsg)
  }
  return parts.join(' · ')
}

function formatTimeAgo(ts?: number | null) {
  if (!ts) return ''
  const diff = Math.max(0, Math.floor(nowSec.value - ts))
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  return `${Math.floor(diff / 86400)} 天前`
}

function goBanner() {
  const b = currentBanner.value
  if (b?.title) {
    router.push({ path: '/discover', query: { kw: b.title.replace(/\s*\(\d{4}\)$/, '') } })
  }
}

function openPath(item: any) {
  if (item.path) {
    router.push(`/files?path=${encodeURIComponent(item.path)}`)
  }
}

let bannerTimer: number | null = null
let pollTimer: number | null = null
let clockTimer: number | null = null
let unmounted = false

function clearPollTimer() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer)
    pollTimer = null
  }
}

const primaryStorage = ref<{ id?: string; name?: string; driver?: string; driver_label?: string } | null>(null)
const primaryDriveLabel = computed(() =>
  primaryStorage.value?.name || s.storage_name || s.driver_label || ''
)
const primaryDriveDriver = computed(() =>
  primaryStorage.value?.driver || s.driver || ''
)

function applyDashboardPayload(d: any) {
  if (!d) return
  let changed = false
  if (d.connections && 'primary_storage' in d.connections) {
    primaryStorage.value = d.connections.primary_storage || null
    if (
      primaryStorage.value?.id &&
      s.storage_id &&
      s.storage_id !== primaryStorage.value.id &&
      (!d.storage || d.storage.storage_id !== primaryStorage.value.id)
    ) {
      Object.assign(s, { available: false, total: 0, used: 0, free: 0, percent: 0, storage_id: primaryStorage.value.id, storage_name: primaryStorage.value.name, error: '' })
    }
  }
  if (d.storage && d.storage.available) {
    Object.assign(s, d.storage)
    changed = true
  } else if (d.storage && d.storage.error && !s.available) {
    s.error = d.storage.error
  }
  if (d.cached && d.media) {
    Object.assign(media, d.media)
    changed = true
  }
  if (typeof d.updated_at === 'number' && d.updated_at > 0) {
    updatedAt.value = d.updated_at
    nowSec.value = Math.floor(Date.now() / 1000)
    changed = true
  }
  if (changed) {
    saveLocalSnapshot()
  }
}

function scheduleRefreshPoll(attempt = 1) {
  clearPollTimer()
  if (unmounted || attempt > 60) {
    syncing.value = false
    return
  }
  pollTimer = window.setTimeout(async () => {
    if (unmounted) return
    try {
      const d = await api.dashboard({ refresh: false, wait: false })
      if (unmounted) return
      applyDashboardPayload(d)
      if (d.refreshing) {
        syncing.value = true
        scheduleRefreshPoll(attempt + 1)
      } else {
        syncing.value = false
        dashLoading.value = false
      }
    } catch {
      if (!unmounted) {
        syncing.value = false
        dashLoading.value = false
      }
    }
  }, 1200)
}

async function load(refresh = true, force = false) {
  clearPollTimer()
  if (!updatedAt.value) {
    dashLoading.value = true
  }
  try {
    const d = await api.dashboard({ refresh, force, wait: false })
    if (unmounted) return
    applyDashboardPayload(d)
    if (d.refreshing) {
      syncing.value = true
      scheduleRefreshPoll(1)
    } else {
      syncing.value = false
    }
  } catch {
    syncing.value = false
  } finally {
    dashLoading.value = false
  }
}

async function loadRecentTransfers() {
  if (!recentTransfers.value.length) {
    transferLoading.value = true
  }
  try {
    const d = await api.history(15)
    if (unmounted) return
    recentTransfers.value = Array.isArray(d.items) ? d.items : []
    saveLocalSnapshot()
  } catch { /* ignore */ } finally {
    transferLoading.value = false
  }
}

async function loadRecommendBanner() {
  try {
    const d = await api.recommend('all')
    if (unmounted) return
    if (Array.isArray(d.items) && d.items.length) {
      const top = d.items.filter((i: any) => i.backdrop || i.poster).slice(0, 5)
      if (top.length) {
        const nextBanners = top.map((i: any) => {
          const rawBackdrop = i.backdrop || i.poster || ''
          return {
            title: `${i.title}${i.year ? ' (' + i.year + ')' : ''}`,
            meta: `${i.year || ''} · ${i.media === 'movie' ? '电影' : '剧集'} · ★ ${i.vote || ''}`,
            overview: i.overview || '',
            backdrop: rawBackdrop.replace('/t/p/w780/', '/t/p/w1280/')
          }
        })
        banners.value = nextBanners
        if (bannerIdx.value >= nextBanners.length) {
          bannerIdx.value = 0
        }
        saveLocalSnapshot()
      }
    }
  } catch { /* fallback to cached/default banners */ }
}

onMounted(() => {
  load(true, false)
  loadRecentTransfers()
  loadRecommendBanner()
  bannerTimer = window.setInterval(() => {
    if (banners.value.length > 1) {
      bannerIdx.value = (bannerIdx.value + 1) % banners.value.length
    }
  }, 8000)
  clockTimer = window.setInterval(() => {
    nowSec.value = Math.floor(Date.now() / 1000)
  }, 30000)
})

onBeforeUnmount(() => {
  unmounted = true
  clearPollTimer()
  if (bannerTimer) clearInterval(bannerTimer)
  if (clockTimer) clearInterval(clockTimer)
})
</script>

<style scoped>
.mp-dashboard {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.mp-grid-row {
  display: grid;
  grid-template-columns: repeat(12, minmax(0, 1fr));
  gap: 16px;
}

.mp-col-4 {
  grid-column: span 4;
}
.mp-col-6 {
  grid-column: span 6;
}
.mp-col-8 {
  grid-column: span 8;
}
.mp-col-12 {
  grid-column: span 12;
}

/* Base White Card */
.mp-card {
  background: #ffffff;
  border-radius: 16px;
  box-shadow: 0 2px 14px rgba(34, 41, 47, 0.045);
  padding: 18px 20px;
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.mp-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}

.mp-card-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #3b354a;
}

.sync-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 9px;
  border-radius: 999px;
  background: #ebf0ff;
  color: #2546d4;
  font-size: 11.5px;
  font-weight: 500;
}
.sync-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #3b63f6;
  animation: sync-pulse 1.2s ease-in-out infinite;
}
@keyframes sync-pulse {
  0%, 100% { opacity: 0.35; transform: scale(0.85); }
  50% { opacity: 1; transform: scale(1.15); }
}
.sync-meta-btn {
  border: 0;
  background: transparent;
  padding: 2px 6px;
  border-radius: 6px;
  font-size: 11.5px;
  color: #8a8d93;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.sync-meta-btn:hover {
  background: #f4f7ff;
  color: #2546d4;
}

/* 1. Full-Width Recommended Media Banner */
.banner-card {
  height: 256px;
  padding: 0;
  overflow: hidden;
  cursor: pointer;
  background: #12131a;
  color: #ffffff;
  justify-content: space-between;
}
.banner-bg {
  position: absolute;
  inset: 0;
  background-size: cover;
  background-position: center 25%;
  transition: transform 0.6s ease;
}
.banner-card:hover .banner-bg {
  transform: scale(1.03);
}
.banner-shade {
  position: absolute;
  inset: 0;
  background:
    linear-gradient(90deg, rgba(12, 12, 18, 0.72) 0%, rgba(12, 12, 18, 0.25) 55%, rgba(12, 12, 18, 0.1) 100%),
    linear-gradient(180deg, rgba(12, 12, 18, 0.22) 0%, rgba(12, 12, 18, 0.86) 100%);
}
.banner-topbar {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 16px 22px;
}
.banner-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  background: rgba(255, 255, 255, 0.14);
  backdrop-filter: blur(8px);
  padding: 5px 12px;
  border-radius: 999px;
  font-size: 12.5px;
  font-weight: 600;
}
.banner-dots {
  display: flex;
  gap: 6px;
}
.banner-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  border: 0;
  background: rgba(255, 255, 255, 0.35);
  cursor: pointer;
  padding: 0;
  transition: width 0.2s ease, background 0.2s ease;
}
.banner-dot.active {
  background: #6082fa;
  width: 18px;
  border-radius: 999px;
}
.banner-content {
  position: relative;
  z-index: 2;
  padding: 0 24px 22px;
  max-width: 68%;
}
.banner-title {
  margin: 0;
  font-size: 24px;
  font-weight: 700;
}
.banner-meta {
  font-size: 13px;
  color: rgba(255, 255, 255, 0.8);
  margin-top: 5px;
}
.banner-overview {
  margin: 8px 0 0;
  font-size: 13px;
  color: rgba(255, 255, 255, 0.85);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.55;
}

/* 2. Storage Card */
.storage-card {
  min-height: 158px;
  justify-content: space-between;
}
.storage-body {
  display: flex;
  align-items: center;
  justify-content: space-between;
  position: relative;
}
.storage-main {
  flex: 1;
  padding-right: 78px;
}
.storage-value {
  font-size: 27px;
  font-weight: 700;
  color: #2e263d;
  line-height: 1.2;
  font-variant-numeric: tabular-nums;
}
.storage-meta {
  font-size: 13px;
  color: #6f6b7d;
  margin-top: 6px;
}
.storage-bar-track {
  margin-top: 10px;
  height: 6px;
  border-radius: 999px;
  background: #ebf0ff;
  overflow: hidden;
}
.storage-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #6082fa 0%, #3b63f6 100%);
  transition: width 0.5s ease;
}
.storage-caption {
  margin-top: 8px;
  font-size: 11.5px;
  color: #8a8d93;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.storage-illustration {
  position: absolute;
  right: 0;
  top: -6px;
  width: 68px;
  height: 68px;
  object-fit: contain;
  pointer-events: none;
}

/* 3. Media Statistic Card */
.media-stat-card {
  min-height: 158px;
}
.media-stat-grid {
  flex: 1;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  align-items: center;
}
.media-stat-item {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 0 18px;
  min-width: 0;
}
.media-stat-item:first-child {
  padding-left: 0;
}
.media-stat-item + .media-stat-item {
  border-left: 1px solid #eceef4;
}
.media-stat-icon {
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.media-stat-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.media-stat-label {
  font-size: 12px;
  color: #8a8d93;
}
.media-stat-num {
  font-size: 19px;
  font-weight: 700;
  color: #2e263d;
  line-height: 1.35;
  font-variant-numeric: tabular-nums;
}
.media-stat-add {
  font-size: 11.5px;
  color: #16a34a;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* 4. Equal-Split Recent Cards (近期整理 & 近期转存) */
.recent-card {
  height: 460px;
}
.mp-pill-btn {
  border: 0;
  background: #ebf0ff;
  color: #2546d4;
  font-size: 12px;
  font-weight: 600;
  padding: 4px 12px;
  border-radius: 999px;
  cursor: pointer;
  transition: background 0.15s ease;
}
.mp-pill-btn:hover {
  background: #ccd9ff;
}
.recent-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  scrollbar-width: none;
  display: flex;
  flex-direction: column;
}
.recent-list::-webkit-scrollbar {
  display: none;
}
.recent-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 2px;
  cursor: pointer;
  transition: opacity 0.15s ease;
}
.recent-row:hover {
  opacity: 0.8;
}
.recent-row + .recent-row {
  border-top: 1px solid #f0f1f6;
}
.recent-info {
  min-width: 0;
  flex: 1;
}
.recent-title {
  font-size: 13.5px;
  font-weight: 600;
  color: #2e263d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.recent-sub {
  font-size: 11.5px;
  color: #8a8d93;
  margin-top: 3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.recent-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.recent-time {
  font-size: 11.5px;
  color: #8a8d93;
  white-space: nowrap;
}
.recent-status-icon {
  flex-shrink: 0;
}
.empty-placeholder {
  flex: 1;
  display: grid;
  place-items: center;
  color: #a0a3ab;
  font-size: 13px;
}

.storage-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.primary-drive-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 0;
  padding: 2px 9px 2px 5px;
  border-radius: 999px;
  background: #ebf0ff;
  color: #1e3a9e;
  font-size: 11.5px;
  font-weight: 600;
  cursor: pointer;
  max-width: 164px;
  transition: background 0.14s ease;
}
.primary-drive-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.primary-drive-pill:hover {
  background: #ccd9ff;
}

@media (max-width: 1100px) {
  .mp-col-4, .mp-col-6, .mp-col-8, .mp-col-12 {
    grid-column: span 12;
  }
  .banner-content {
    max-width: 100%;
  }
}

@media (max-width: 768px) {
  .mp-dashboard,
  .mp-grid-row {
    gap: 12px;
  }

  .mp-card {
    padding: 14px;
    border-radius: 14px;
  }

  .mp-card-header {
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 10px;
  }

  .banner-card {
    height: 196px;
  }

  .banner-topbar {
    padding: 12px 14px;
  }

  .banner-content {
    padding: 0 14px 14px;
  }

  .banner-title {
    font-size: 19px;
    line-height: 1.25;
  }

  .banner-meta {
    font-size: 12px;
    margin-top: 4px;
  }

  .banner-overview {
    font-size: 12px;
    margin-top: 5px;
    line-height: 1.45;
  }

  .storage-card,
  .media-stat-card {
    min-height: auto;
  }

  .storage-main {
    padding-right: 58px;
  }

  .storage-value {
    font-size: 23px;
  }

  .storage-caption {
    white-space: normal;
    line-height: 1.4;
  }

  .storage-illustration {
    width: 52px;
    height: 52px;
    top: 0;
  }

  .recent-card {
    height: auto;
    max-height: 360px;
  }

  .recent-row {
    padding: 11px 2px;
    gap: 10px;
  }
}

@media (max-width: 640px) {
  .media-stat-item {
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 6px;
    padding: 6px;
  }

  .media-stat-item:first-child {
    padding-left: 6px;
  }

  .media-stat-icon {
    width: 36px;
    height: 36px;
  }

  .media-stat-copy {
    align-items: center;
  }

  .media-stat-num {
    font-size: 18px;
  }

  .media-stat-add {
    font-size: 11px;
    white-space: normal;
  }
}
</style>
