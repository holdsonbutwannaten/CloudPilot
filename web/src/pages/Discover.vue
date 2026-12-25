<template>
  <div class="mp-discover-hub">
    <!-- ==================== 1. Global Search Results Mode ==================== -->
    <template v-if="isSearchActive">
      <div class="mp-hub-header">
        <div class="mp-search-title-group">
          <h2 class="mp-hub-heading">搜索结果</h2>
          <button
            type="button"
            class="mp-kw-chip"
            title="退出搜索，返回浏览"
            @click="clearSearch"
          >
            <span>「{{ routeKw }}」</span>
            <svg viewBox="0 0 24 24" width="14" height="14">
              <path fill="currentColor" d="M19 6.41L17.59 5L12 10.59L6.41 5L5 6.41L10.59 12L5 17.59L6.41 19L12 13.41L17.59 19L19 17.59L13.41 12L19 6.41Z"/>
            </svg>
          </button>
        </div>

        <div class="mp-mode-switch">
          <button
            type="button"
            class="mp-mode-pill"
            :class="{ active: searchMode === 'tmdb' }"
            @click="switchSearchMode('tmdb')"
          >
            影视条目 (TMDB)
          </button>
          <button
            type="button"
            class="mp-mode-pill"
            :class="{ active: searchMode === 'pansou' }"
            @click="switchSearchMode('pansou')"
          >
            网盘资源 (PanSou)
          </button>
        </div>
      </div>

      <!-- Search: TMDB Poster Grid -->
      <n-spin v-if="searchMode === 'tmdb'" :show="searchLoading">
        <div v-if="searchItems.length" class="mp-poster-grid">
          <MediaCard
            v-for="it in searchItems"
            :key="it.media + '-' + it.id"
            :item="it"
          />
        </div>

        <div v-if="searchItems.length" ref="sentinelRef" class="mp-scroll-sentinel">
          <span v-if="searchLoadingMore" class="mp-loading-more">正在加载更多影片...</span>
          <span v-else-if="!searchHasMore" class="mp-no-more">已加载全部内容</span>
        </div>

        <n-empty
          v-else-if="!searchLoading"
          :description="`未找到「${routeKw}」相关影视条目，试试切换到「网盘资源 (PanSou)」直搜`"
          style="margin: 60px 0"
        >
          <template #extra>
            <n-button size="small" type="primary" ghost @click="switchSearchMode('pansou')">
              去网盘资源 (PanSou) 搜索
            </n-button>
          </template>
        </n-empty>
      </n-spin>

      <!-- Search: PanSou Direct Netdisk Results -->
      <PansouPanel
        v-else
        :keyword="routeKw"
        @search="onSearchResultPansouSearch"
      />
    </template>

    <!-- ==================== 2. Tab: 推荐 (Recommend) ==================== -->
    <template v-else-if="activeTab === 'recommend'">
      <n-spin :show="recLoading">
        <!-- Expanded single-section infinite grid ("更多 ›") -->
        <template v-if="expandedKey">
          <div class="mp-hub-header">
            <h2 class="mp-hub-heading">{{ expandedTitle }}</h2>
            <button type="button" class="mp-back-btn" @click="closeExpanded">‹ 返回推荐</button>
          </div>

          <div v-if="expandedItems.length" class="mp-poster-grid" style="margin-top: 16px">
            <MediaCard
              v-for="it in expandedItems"
              :key="it.media + '-' + it.id"
              :item="it"
            />
          </div>

          <div v-if="expandedItems.length" ref="sentinelRef" class="mp-scroll-sentinel">
            <span v-if="expandedLoadingMore" class="mp-loading-more">正在加载更多影片...</span>
            <span v-else-if="!expandedHasMore" class="mp-no-more">已加载全部内容</span>
          </div>

          <n-empty
            v-else-if="!recLoading && !recError"
            description="暂无推荐内容"
            style="margin: 56px 0"
          />
        </template>

        <!-- Multi-shelf horizontal rows + category pills -->
        <template v-else>
          <div class="mp-cat-bar">
            <button
              v-for="cat in recCats"
              :key="cat.key"
              type="button"
              class="mp-cat-pill"
              :class="{ active: activeCat === cat.key }"
              @click="selectRecCat(cat.key)"
            >
              {{ cat.label }}
            </button>
          </div>

          <div class="mp-shelves">
            <section
              v-for="sec in sections"
              :key="sec.key"
              class="mp-shelf-section"
            >
              <div class="mp-shelf-header">
                <div class="mp-shelf-title-wrap">
                  <span class="mp-shelf-bar"></span>
                  <h3 class="mp-shelf-title">{{ sec.title }}</h3>
                </div>
                <span class="mp-shelf-more" @click="openExpanded(sec)">更多 ›</span>
              </div>

              <div class="mp-shelf-row">
                <div
                  v-for="it in sec.items"
                  :key="sec.key + '-' + it.media + '-' + it.id"
                  class="mp-shelf-card"
                >
                  <MediaCard :item="it" />
                </div>
              </div>
            </section>
          </div>
        </template>

        <n-empty v-if="recError" :description="recError" style="margin: 40px 0" />
      </n-spin>
    </template>

    <!-- ==================== 3. Tab: 探索 (Explore / Filter) ==================== -->
    <template v-else-if="activeTab === 'explore'">
      <div class="mp-filter-card">
        <div class="mp-filter-group">
          <div class="mp-seg-group">
            <button
              v-for="m in mediaOpt"
              :key="m.value"
              type="button"
              class="mp-seg-btn"
              :class="{ active: expMedia === m.value }"
              @click="onExpMedia(m.value)"
            >
              {{ m.label }}
            </button>
          </div>

          <n-select
            v-model:value="expGenre"
            :options="genreOpt"
            clearable
            size="small"
            placeholder="全部类型"
            class="mp-filter-select"
            @update:value="resetExplore"
          />

          <n-input
            v-model:value="expYear"
            clearable
            size="small"
            placeholder="年份，如 2026"
            class="mp-filter-year"
            @keyup.enter="resetExplore"
            @blur="onYearBlur"
            @clear="resetExplore"
          />
        </div>

        <div class="mp-filter-right">
          <div class="mp-seg-group">
            <button
              v-for="st in sortOpt"
              :key="st.value"
              type="button"
              class="mp-seg-btn"
              :class="{ active: expSort === st.value }"
              @click="onExpSort(st.value)"
            >
              {{ st.label }}
            </button>
          </div>

          <button
            v-if="expGenre || expYear"
            type="button"
            class="mp-reset-btn"
            @click="clearExploreFilters"
          >
            重置
          </button>
        </div>
      </div>

      <n-spin :show="expLoading">
        <div v-if="expItems.length" class="mp-poster-grid" style="margin-top: 16px">
          <MediaCard
            v-for="it in expItems"
            :key="it.media + '-' + it.id"
            :item="it"
          />
        </div>

        <div v-if="expItems.length" ref="sentinelRef" class="mp-scroll-sentinel">
          <span v-if="expLoadingMore" class="mp-loading-more">正在加载更多影片...</span>
          <span v-else-if="!expHasMore" class="mp-no-more">已加载全部内容</span>
        </div>

        <n-empty
          v-else-if="!expLoading && !expError"
          description="没有符合条件的影片，换个筛选条件试试"
          style="margin: 56px 0"
        />
        <n-empty v-if="expError" :description="expError" style="margin: 40px 0" />
      </n-spin>
    </template>

    <!-- ==================== 4. Tab: 网盘直搜 (PanSou) ==================== -->
    <template v-else>
      <PansouPanel
        :keyword="routeKw"
        @search="onPansouTabSearch"
      />
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NSelect, NInput, NButton, NSpin, NEmpty, useMessage } from 'naive-ui'
import { api } from '../api'
import { getDiscoverSearchKw, getDiscoverSectionKey, getDiscoverSectionTitle } from '../discoverQuery'
import MediaCard from '../components/MediaCard.vue'
import PansouPanel from '../components/PansouPanel.vue'

type HubTab = 'recommend' | 'explore' | 'pansou'

const route = useRoute()
const router = useRouter()
const message = useMessage()

// ==================== Route-driven Hub State ====================
const activeTab = computed<HubTab>(() => {
  const t = String(route.query.tab || '')
  if (t === 'explore' || t === 'pansou' || t === 'recommend') return t
  return 'recommend'
})
const expandedKey = computed(() => getDiscoverSectionKey(route.query))
const routeKw = computed(() => getDiscoverSearchKw(route.query))
const isSearchActive = computed(() => Boolean(routeKw.value) && activeTab.value !== 'pansou')
const searchMode = computed<'tmdb' | 'pansou'>(() => (route.query.mode === 'pansou' ? 'pansou' : 'tmdb'))
const activeCat = computed(() => String(route.query.cat || 'all'))
const lastBrowseTab = ref<'recommend' | 'explore'>('recommend')

watch(
  [activeTab, isSearchActive],
  ([tab, searching]) => {
    if (!searching && (tab === 'recommend' || tab === 'explore')) {
      lastBrowseTab.value = tab
    }
  },
  { immediate: true }
)

// ==================== Shared Infinite-Scroll Helpers ====================
const sentinelRef = ref<HTMLElement | null>(null)
let io: IntersectionObserver | null = null
let resizeTimer: number | null = null

function mergeUnique(target: any[], incoming: any[]) {
  const seen = new Set(target.map((x) => `${x.media}-${x.id}`))
  let added = 0
  for (const it of incoming) {
    const k = `${it.media}-${it.id}`
    if (!seen.has(k)) {
      seen.add(k)
      target.push(it)
      added++
    }
  }
  return added
}

function viewportNeedsMore() {
  const el = document.querySelector('.mp-content') as HTMLElement | null
  if (!el) return false
  return el.scrollHeight <= el.clientHeight + 240
}

function hasActiveInfiniteGrid() {
  if (isSearchActive.value) return searchMode.value === 'tmdb'
  if (activeTab.value === 'explore') return true
  if (activeTab.value === 'recommend') return Boolean(expandedKey.value)
  return false
}

function loadMoreActive() {
  if (isSearchActive.value && searchMode.value === 'tmdb') {
    loadMoreSearch()
  } else if (!isSearchActive.value && activeTab.value === 'explore') {
    loadMoreExplore()
  } else if (!isSearchActive.value && activeTab.value === 'recommend' && expandedKey.value) {
    loadNextExpandedPage()
  }
}

function setupObserver() {
  if (io) {
    io.disconnect()
    io = null
  }
  if (!sentinelRef.value || !hasActiveInfiniteGrid()) return
  const scrollRoot = document.querySelector('.mp-content')
  io = new IntersectionObserver(
    (entries) => {
      if (entries[0]?.isIntersecting) {
        loadMoreActive()
      }
    },
    {
      root: scrollRoot || null,
      rootMargin: '420px'
    }
  )
  io.observe(sentinelRef.value)
}

function onContainerScroll() {
  if (!hasActiveInfiniteGrid()) return
  const el = document.querySelector('.mp-content') as HTMLElement | null
  if (!el) return
  if (el.scrollHeight - el.scrollTop - el.clientHeight < 480) {
    loadMoreActive()
  }
}

function onWindowResize() {
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  resizeTimer = window.setTimeout(() => {
    if (hasActiveInfiniteGrid() && viewportNeedsMore()) {
      loadMoreActive()
    }
  }, 180)
}

// ==================== 1. Global Search Results (TMDB) ====================
const searchItems = ref<any[]>([])
const searchLoading = ref(false)
const searchLoadingMore = ref(false)
const searchHasMore = ref(true)
const searchPage = ref(1)
let searchSeq = 0
let loadedSearchKw = ''

async function runTmdbSearch(query: string) {
  const q = query.trim()
  if (!q) return
  const seq = ++searchSeq
  loadedSearchKw = q
  searchLoading.value = true
  searchLoadingMore.value = false
  searchPage.value = 1
  searchHasMore.value = true
  searchItems.value = []
  try {
    const d = await api.tmdbSearch(q, 1)
    if (seq !== searchSeq) return
    const list = d.items || []
    mergeUnique(searchItems.value, list)
    if (!list.length) searchHasMore.value = false
  } catch (e: any) {
    if (seq === searchSeq) {
      searchHasMore.value = false
      message.error(e.message)
    }
  } finally {
    if (seq === searchSeq) searchLoading.value = false
  }

  if (seq !== searchSeq) return
  await nextTick()
  setupObserver()
  if (searchHasMore.value && viewportNeedsMore()) {
    await loadMoreSearch(seq)
  }
}

async function loadMoreSearch(seq = searchSeq) {
  if (!isSearchActive.value || searchMode.value !== 'tmdb') return
  if (searchLoading.value || searchLoadingMore.value || !searchHasMore.value || seq !== searchSeq) return
  const q = routeKw.value
  if (!q) return
  searchLoadingMore.value = true
  const nextPage = searchPage.value + 1
  try {
    const d = await api.tmdbSearch(q, nextPage)
    if (seq !== searchSeq) return
    const list = d.items || []
    searchPage.value = nextPage
    if (!list.length || nextPage >= 15) {
      searchHasMore.value = false
    } else {
      const added = mergeUnique(searchItems.value, list)
      if (added === 0) searchHasMore.value = false
    }
  } catch {
    if (seq === searchSeq) searchHasMore.value = false
  } finally {
    if (seq === searchSeq) searchLoadingMore.value = false
  }

  await nextTick()
  if (seq === searchSeq && searchHasMore.value && searchPage.value < 5 && viewportNeedsMore()) {
    await loadMoreSearch(seq)
  }
}

function switchSearchMode(nextMode: 'tmdb' | 'pansou') {
  router.replace({
    path: '/discover',
    query: nextMode === 'pansou'
      ? { kw: routeKw.value, mode: 'pansou' }
      : { kw: routeKw.value }
  })
}

function clearSearch() {
  router.push({
    path: '/discover',
    query: lastBrowseTab.value === 'explore' ? { tab: 'explore' } : {}
  })
}

function onSearchResultPansouSearch(nextKw: string) {
  if (nextKw && nextKw !== routeKw.value) {
    router.replace({ path: '/discover', query: { kw: nextKw, mode: 'pansou' } })
  }
}

function onPansouTabSearch(nextKw: string) {
  if (nextKw !== routeKw.value) {
    router.replace({ path: '/discover', query: { tab: 'pansou', kw: nextKw } })
  }
}

// ==================== 2. 推荐 (Recommend Shelves + Expanded Grid) ====================
const recCats = [
  { key: 'all', label: '全部' },
  { key: 'movie', label: '电影' },
  { key: 'tv', label: '电视剧' },
  { key: 'anime', label: '动漫' },
  { key: 'rank', label: '榜单' }
]

const sectionTitleMap: Record<string, string> = {
  trending: '流行趋势',
  now_playing: '正在热映',
  popular_tv: '热播剧集',
  bangumi: 'Bangumi每日放送',
  anilist: 'AniList 当前趋势',
  popular_movie: '院线热门电影',
  top_movie: '华语高分电影',
  top_tv: '华语高分剧集'
}

const allSections = ref<any[]>([])
const recLoaded = ref(false)
const recLoading = ref(false)
const recError = ref('')

const expandedItems = ref<any[]>([])
const expandedPage = ref(1)
const expandedLoadingMore = ref(false)
const expandedHasMore = ref(true)
let expandedSeq = 0

const expandedTitle = computed(() => {
  const queryTitle = getDiscoverSectionTitle(route.query)
  if (queryTitle) return queryTitle
  const found = allSections.value.find((s) => s.key === expandedKey.value)
  return found?.title || sectionTitleMap[expandedKey.value] || '推荐列表'
})

const sections = computed(() => {
  const cat = activeCat.value
  const list = allSections.value || []
  if (cat === 'movie') return list.filter((s) => s.cat === 'movie' || s.key === 'top_movie')
  if (cat === 'tv') return list.filter((s) => s.cat === 'tv' || s.key === 'top_tv')
  if (cat === 'anime') return list.filter((s) => s.cat === 'anime')
  if (cat === 'rank') return list.filter((s) => s.cat === 'rank' || s.key === 'trending')
  return list
})

function selectRecCat(key: string) {
  const q: Record<string, any> = {}
  if (key !== 'all') q.cat = key
  router.replace({ path: '/discover', query: q })
}

function openExpanded(sec: any) {
  router.push({
    path: '/discover',
    query: {
      ...(activeCat.value !== 'all' ? { cat: activeCat.value } : {}),
      sec: sec.key,
      title: sec.title
    }
  })
}

function closeExpanded() {
  const q: Record<string, any> = {}
  if (activeCat.value !== 'all') q.cat = activeCat.value
  router.push({ path: '/discover', query: q })
}

async function ensureRecommendLoaded() {
  if (recLoaded.value || recLoading.value) return
  recLoading.value = true
  recError.value = ''
  try {
    const d = await api.recommend('all')
    allSections.value = d.sections || []
    recLoaded.value = true
  } catch (e: any) {
    recError.value = e.message || '加载推荐数据失败'
  } finally {
    recLoading.value = false
  }
}

async function loadNextExpandedPage(seq = expandedSeq) {
  const key = expandedKey.value
  if (!key || expandedLoadingMore.value || !expandedHasMore.value || seq !== expandedSeq) return
  expandedLoadingMore.value = true
  const nextPage = expandedPage.value + 1
  try {
    const d = await api.recommendSection(key, nextPage)
    if (seq !== expandedSeq) return
    const list = d.items || []
    expandedPage.value = nextPage
    if (!list.length) {
      expandedHasMore.value = false
    } else {
      const added = mergeUnique(expandedItems.value, list)
      if (added === 0 && nextPage < 15) {
        expandedLoadingMore.value = false
        await loadNextExpandedPage(seq)
        return
      }
      if (nextPage >= 25) expandedHasMore.value = false
    }
  } catch {
    if (seq === expandedSeq) expandedHasMore.value = false
  } finally {
    if (seq === expandedSeq) expandedLoadingMore.value = false
  }

  await nextTick()
  if (seq === expandedSeq && expandedHasMore.value && expandedKey.value && expandedPage.value < 6 && viewportNeedsMore()) {
    await loadNextExpandedPage(seq)
  }
}

async function initExpandedSection(key: string) {
  const seq = ++expandedSeq
  if (!key) {
    expandedItems.value = []
    return
  }
  expandedPage.value = 1
  expandedHasMore.value = true
  expandedItems.value = []
  recError.value = ''

  const existingSec = allSections.value.find((s) => s.key === key)
  if (existingSec?.items?.length) {
    mergeUnique(expandedItems.value, existingSec.items)
  } else {
    recLoading.value = true
    try {
      const d = await api.recommendSection(key, 1)
      if (seq !== expandedSeq) return
      mergeUnique(expandedItems.value, d.items || [])
    } catch (e: any) {
      if (seq === expandedSeq) recError.value = e.message || '加载失败'
    } finally {
      if (seq === expandedSeq) recLoading.value = false
    }
  }

  if (seq !== expandedSeq) return
  await nextTick()
  setupObserver()
  if (expandedHasMore.value && viewportNeedsMore()) {
    await loadNextExpandedPage(seq)
  }
}

// ==================== 3. 探索 (Filter & Browse Grid) ====================
const mediaOpt = [
  { label: '电影', value: 'movie' },
  { label: '剧集', value: 'tv' }
]
const sortOpt = [
  { label: '热度', value: 'popularity.desc' },
  { label: '评分', value: 'vote_average.desc' },
  { label: '最新', value: 'primary_release_date.desc' }
]

const expMedia = ref('movie')
const expGenre = ref<string | null>(null)
const expYear = ref('')
const expSort = ref('popularity.desc')
const expItems = ref<any[]>([])
const genreOpt = ref<any[]>([])
const expLoading = ref(false)
const expLoadingMore = ref(false)
const expHasMore = ref(true)
const expPage = ref(1)
const expError = ref('')
const expInitialized = ref(false)
let expSeq = 0
let lastAppliedYear = ''

async function loadGenres() {
  try {
    const d = await api.genres(expMedia.value)
    genreOpt.value = (d.items || []).map((g: any) => ({ label: g.name, value: String(g.id) }))
  } catch {
    genreOpt.value = []
  }
}

async function loadMoreExplore(seq = expSeq) {
  if (isSearchActive.value || activeTab.value !== 'explore') return
  if (expLoading.value || expLoadingMore.value || !expHasMore.value || seq !== expSeq) return
  expLoadingMore.value = true
  const nextPage = expPage.value + 1
  try {
    const d = await api.discover(expMedia.value, expGenre.value || '', expYear.value.trim(), expSort.value, nextPage)
    if (seq !== expSeq) return
    expPage.value = nextPage
    const list = d.items || []
    if (!list.length || nextPage >= 25) {
      expHasMore.value = false
    } else {
      const added = mergeUnique(expItems.value, list)
      if (added === 0) expHasMore.value = false
    }
  } catch {
    if (seq === expSeq) expHasMore.value = false
  } finally {
    if (seq === expSeq) expLoadingMore.value = false
  }

  await nextTick()
  if (seq === expSeq && expHasMore.value && expPage.value < 6 && viewportNeedsMore()) {
    await loadMoreExplore(seq)
  }
}

async function resetExplore() {
  const seq = ++expSeq
  lastAppliedYear = expYear.value.trim()
  expInitialized.value = true
  expLoading.value = true
  expLoadingMore.value = false
  expError.value = ''
  expPage.value = 1
  expHasMore.value = true
  expItems.value = []
  try {
    const d = await api.discover(expMedia.value, expGenre.value || '', lastAppliedYear, expSort.value, 1)
    if (seq !== expSeq) return
    const list = d.items || []
    mergeUnique(expItems.value, list)
    if (!list.length) expHasMore.value = false
  } catch (e: any) {
    if (seq === expSeq) {
      expHasMore.value = false
      expError.value = e.message
    }
  } finally {
    if (seq === expSeq) expLoading.value = false
  }

  if (seq !== expSeq) return
  await nextTick()
  setupObserver()
  if (expHasMore.value && viewportNeedsMore()) {
    await loadMoreExplore(seq)
  }
}

function onExpMedia(val: string) {
  if (expMedia.value === val) return
  expMedia.value = val
  expGenre.value = null
  loadGenres()
  resetExplore()
}

function onExpSort(val: string) {
  if (expSort.value === val) return
  expSort.value = val
  resetExplore()
}

function onYearBlur() {
  if (expYear.value.trim() !== lastAppliedYear) {
    resetExplore()
  }
}

function clearExploreFilters() {
  expGenre.value = null
  expYear.value = ''
  resetExplore()
}

// ==================== Sync on Route & Tab Changes ====================
async function syncView() {
  if (isSearchActive.value) {
    if (searchMode.value === 'tmdb') {
      if (routeKw.value !== loadedSearchKw || !searchItems.value.length) {
        await runTmdbSearch(routeKw.value)
      } else {
        await nextTick()
        setupObserver()
      }
    } else if (io) {
      io.disconnect()
      io = null
    }
    return
  }

  if (activeTab.value === 'recommend') {
    await ensureRecommendLoaded()
    if (isSearchActive.value || activeTab.value !== 'recommend') return
    if (expandedKey.value) {
      await initExpandedSection(expandedKey.value)
    } else {
      expandedSeq++
      expandedLoadingMore.value = false
      if (io) {
        io.disconnect()
        io = null
      }
    }
  } else if (activeTab.value === 'explore') {
    if (!expInitialized.value) {
      await loadGenres()
      await resetExplore()
    } else {
      await nextTick()
      setupObserver()
      if (expHasMore.value && viewportNeedsMore()) {
        await loadMoreExplore()
      }
    }
  } else if (io) {
    io.disconnect()
    io = null
  }
}

watch(
  () => [route.query.tab, route.query.kw, route.query.title, route.query.mode, route.query.sec],
  () => {
    const scrollRoot = document.querySelector('.mp-content')
    if (scrollRoot) scrollRoot.scrollTop = 0
    syncView()
  }
)

onMounted(() => {
  const el = document.querySelector('.mp-content')
  if (el) el.addEventListener('scroll', onContainerScroll, { passive: true })
  window.addEventListener('resize', onWindowResize)
  syncView()
})

onBeforeUnmount(() => {
  searchSeq++
  expandedSeq++
  expSeq++
  if (io) io.disconnect()
  if (resizeTimer !== null) window.clearTimeout(resizeTimer)
  const el = document.querySelector('.mp-content')
  if (el) el.removeEventListener('scroll', onContainerScroll)
  window.removeEventListener('resize', onWindowResize)
})
</script>

<style scoped>
.mp-discover-hub {
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-top: 2px;
}

.mp-hub-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.mp-hub-heading {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  color: #2546d4;
}

.mp-search-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.mp-kw-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 1px solid #ccd9ff;
  background: #f4f7ff;
  color: #1e3a9e;
  font-size: 13px;
  font-weight: 600;
  padding: 4px 10px 4px 12px;
  border-radius: 999px;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}
.mp-kw-chip:hover {
  background: #ebf0ff;
  border-color: #93aafd;
}

.mp-mode-switch {
  display: flex;
  gap: 8px;
}

.mp-mode-pill {
  border: 1px solid #e0e3ec;
  background: #ffffff;
  color: #4b465c;
  font-size: 12.5px;
  font-weight: 600;
  padding: 5px 14px;
  border-radius: 999px;
  cursor: pointer;
  transition: all 0.15s ease;
}
.mp-mode-pill.active {
  background: #ebf0ff;
  border-color: #93aafd;
  color: #2546d4;
}

.mp-back-btn {
  border: 0;
  background: #ebf0ff;
  color: #2546d4;
  font-size: 12.5px;
  font-weight: 600;
  padding: 5px 14px;
  border-radius: 999px;
  cursor: pointer;
  transition: background 0.15s ease;
}
.mp-back-btn:hover {
  background: #ccd9ff;
}

/* Recommend category filter pills */
.mp-cat-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.mp-cat-pill {
  border: 1px solid transparent;
  background: #ffffff;
  color: #4b465c;
  font-size: 13px;
  font-weight: 500;
  padding: 6px 15px;
  border-radius: 999px;
  cursor: pointer;
  box-shadow: 0 1px 6px rgba(34, 41, 47, 0.04);
  transition: all 0.15s ease;
}
.mp-cat-pill:hover {
  color: #2546d4;
}
.mp-cat-pill.active {
  background: #3b63f6;
  color: #ffffff;
  font-weight: 600;
  box-shadow: 0 4px 12px rgba(59, 99, 246, 0.28);
}

/* Shelves */
.mp-shelves {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.mp-shelf-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mp-shelf-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 2px;
}

.mp-shelf-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
}

.mp-shelf-bar {
  width: 3.5px;
  height: 16px;
  border-radius: 3px;
  background: #3b63f6;
}

.mp-shelf-title {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  color: #1e293b;
}

.mp-shelf-more {
  font-size: 13px;
  font-weight: 500;
  color: #2546d4;
  cursor: pointer;
  user-select: none;
  transition: opacity 0.15s ease;
}
.mp-shelf-more:hover {
  opacity: 0.8;
}

.mp-shelf-row {
  display: flex;
  gap: 14px;
  overflow-x: auto;
  padding: 4px 2px 10px;
  scrollbar-width: none;
}
.mp-shelf-row::-webkit-scrollbar {
  display: none;
}

.mp-shelf-card {
  width: 152px;
  flex-shrink: 0;
}

/* Explore Filter Card */
.mp-filter-card {
  background: #ffffff;
  border-radius: 14px;
  padding: 12px 16px;
  box-shadow: 0 2px 12px rgba(34, 41, 47, 0.04);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.mp-filter-group,
.mp-filter-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.mp-seg-group {
  display: inline-flex;
  align-items: center;
  background: #f4f6fc;
  padding: 3px;
  border-radius: 10px;
  gap: 2px;
}

.mp-seg-btn {
  border: 0;
  background: transparent;
  color: #5b566b;
  font-size: 12.5px;
  font-weight: 500;
  padding: 5px 12px;
  border-radius: 7px;
  cursor: pointer;
  transition: all 0.15s ease;
}
.mp-seg-btn:hover {
  color: #2e263d;
}
.mp-seg-btn.active {
  background: #ffffff;
  color: #2546d4;
  font-weight: 600;
  box-shadow: 0 1px 4px rgba(34, 41, 47, 0.08);
}

.mp-filter-select {
  width: 150px;
}

.mp-filter-year {
  width: 130px;
}

.mp-reset-btn {
  border: 0;
  background: transparent;
  color: #8a8d93;
  font-size: 12.5px;
  cursor: pointer;
  padding: 4px 8px;
  border-radius: 6px;
}
.mp-reset-btn:hover {
  background: #f4f7ff;
  color: #2546d4;
}

/* Full-width responsive poster grid */
.mp-poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 16px;
}

.mp-scroll-sentinel {
  display: flex;
  align-items: center;
  justify-content: center;
  min-height: 44px;
  padding: 12px 0 24px;
}

.mp-loading-more {
  font-size: 13px;
  color: #2546d4;
  font-weight: 500;
}

.mp-no-more {
  font-size: 12.5px;
  color: #9ca3af;
}

@media (max-width: 768px) {
  .mp-discover-hub {
    gap: 12px;
  }

  .mp-hub-header {
    gap: 10px;
  }

  .mp-hub-heading {
    font-size: 18px;
  }

  .mp-mode-switch {
    width: 100%;
  }

  .mp-mode-pill {
    flex: 1;
    text-align: center;
    padding: 6px 10px;
  }

  .mp-cat-bar {
    flex-wrap: nowrap;
    overflow-x: auto;
    scrollbar-width: none;
    padding-bottom: 2px;
    margin-bottom: 12px;
    -webkit-overflow-scrolling: touch;
  }
  .mp-cat-bar::-webkit-scrollbar {
    display: none;
  }

  .mp-cat-pill {
    flex-shrink: 0;
    padding: 5px 13px;
    font-size: 12.5px;
  }

  .mp-shelves {
    gap: 16px;
  }

  .mp-shelf-row {
    gap: 10px;
    -webkit-overflow-scrolling: touch;
  }

  .mp-shelf-card {
    width: 126px;
  }

  .mp-filter-card {
    padding: 12px;
    gap: 10px;
  }

  .mp-filter-group,
  .mp-filter-right {
    width: 100%;
  }

  .mp-filter-select,
  .mp-filter-year {
    flex: 1 1 120px;
    width: auto;
    min-width: 0;
  }

  .mp-filter-right {
    justify-content: space-between;
  }

  .mp-poster-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
}

@media (max-width: 480px) {
  .mp-poster-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
}
</style>
