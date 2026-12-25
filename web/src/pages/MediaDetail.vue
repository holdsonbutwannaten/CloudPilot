<template>
  <n-spin :show="loading">
    <div v-if="detail.id" class="mp-detail-page">
      <!-- Top Hero Banner with Backdrop -->
      <div class="mp-hero">
        <div
          class="mp-hero-backdrop"
          :style="detail.backdrop ? { backgroundImage: `url(${detail.backdrop})` } : {}"
        ></div>
        <div class="mp-hero-gradient"></div>

        <div class="mp-hero-inner">
          <div class="mp-hero-left">
            <img v-if="detail.poster" :src="detail.poster" :alt="detail.title" class="mp-hero-poster" />
            <div v-else class="mp-hero-poster fallback">{{ (detail.title || '').slice(0, 2) }}</div>

            <div class="mp-hero-meta">
              <h1 class="mp-hero-title">
                {{ detail.title }}
                <span v-if="detail.year" class="mp-hero-year">({{ detail.year }})</span>
              </h1>
              <div class="mp-hero-sub">
                <span v-if="detail.runtime">{{ detail.runtime }} 分钟</span>
                <span v-if="detail.runtime && detail.genres?.length"> | </span>
                <span v-if="detail.genres?.length">{{ detail.genres.join('、') }}</span>
              </div>
            </div>
          </div>

          <div class="mp-hero-actions">
            <button type="button" class="mp-hero-btn btn-purple" @click="goPansouSearch()">
              <svg viewBox="0 0 24 24" width="16" height="16">
                <path fill="currentColor" d="M9.5 3A6.5 6.5 0 0 1 16 9.5c0 1.61-.59 3.09-1.56 4.23l.27.27h.79l5 5l-1.5 1.5l-5-5v-.79l-.27-.27A6.516 6.516 0 0 1 9.5 16A6.5 6.5 0 0 1 3 9.5A6.5 6.5 0 0 1 9.5 3m0 2C7 5 5 7 5 9.5S7 14 9.5 14S14 12 14 9.5S12 5 9.5 5Z"/>
              </svg>
              搜索资源
            </button>

            <button type="button" class="mp-hero-btn btn-blue" @click="goPansouSearch('字幕')">
              <svg viewBox="0 0 24 24" width="16" height="16">
                <path fill="currentColor" d="M20 4H4c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2m0 14H4V6h16v12M6 10h2v2H6v-2m0 4h8v2H6v-2m10 0h2v2h-2v-2m-6-4h8v2h-8v-2Z"/>
              </svg>
              搜索字幕
            </button>

            <button
              type="button"
              class="mp-hero-btn btn-orange"
              :disabled="heroSubBusy"
              @click="onHeroSubscribe"
            >
              <svg viewBox="0 0 24 24" width="16" height="16">
                <path fill="#f59e0b" d="m12 21.35l-1.45-1.32C5.4 15.36 2 12.27 2 8.5C2 5.41 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.08C13.09 3.81 14.76 3 16.5 3C19.58 3 22 5.41 22 8.5c0 3.77-3.4 6.86-8.55 11.53L12 21.35Z"/>
              </svg>
              <span v-if="detail.media === 'tv'">
                {{ subscribedSeasonCount > 0 ? `已订阅 ${subscribedSeasonCount} 季` : '订阅剧集' }}
              </span>
              <span v-else>
                {{ detail.subscribed ? '已订阅' : '订阅电影' }}
              </span>
            </button>
            <n-tag v-if="detail.subscribed && detail.storage_name && (detail.media !== 'tv' || !detail.seasons?.length)" size="small" type="primary" :bordered="false">
              存至：{{ detail.storage_name }}
            </n-tag>
            <n-tag v-if="heroTransfer" size="small" :type="heroTransfer.type" :title="transferErrorText(detail)">
              {{ heroTransfer.label }}
            </n-tag>
          </div>
        </div>
      </div>

      <!-- Main Body: Left Content + Right Info Table -->
      <div class="mp-detail-body">
        <div class="mp-detail-main">
          <!-- 简介 -->
          <section class="mp-sec">
            <h2 class="mp-sec-title">简介</h2>
            <p class="mp-overview">{{ detail.overview }}</p>

            <!-- Directors -->
            <div v-if="detail.directors?.length" class="mp-crew-grid">
              <div v-for="(d, idx) in detail.directors" :key="idx" class="mp-crew-item">
                <div class="mp-crew-job">{{ d.job }}</div>
                <div class="mp-crew-name">{{ d.name }}</div>
              </div>
            </div>

            <!-- External Links -->
            <div class="mp-ext-links">
              <a
                :href="`https://www.themoviedb.org/${detail.media}/${detail.id}`"
                target="_blank"
                rel="noopener"
                class="mp-ext-pill"
              >
                <svg viewBox="0 0 24 24" width="14" height="14">
                  <path fill="currentColor" d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1M8 13h8v-2H8v2m9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5Z"/>
                </svg>
                TheMovieDb
              </a>
              <a
                v-if="detail.external_ids?.imdb"
                :href="`https://www.imdb.com/title/${detail.external_ids.imdb}`"
                target="_blank"
                rel="noopener"
                class="mp-ext-pill"
              >
                <svg viewBox="0 0 24 24" width="14" height="14">
                  <path fill="currentColor" d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1M8 13h8v-2H8v2m9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5Z"/>
                </svg>
                IMDb
              </a>
              <a
                v-if="detail.external_ids?.tvdb"
                :href="`https://thetvdb.com/?id=${detail.external_ids.tvdb}&tab=series`"
                target="_blank"
                rel="noopener"
                class="mp-ext-pill"
              >
                <svg viewBox="0 0 24 24" width="14" height="14">
                  <path fill="currentColor" d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1M8 13h8v-2H8v2m9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5Z"/>
                </svg>
                TheTvDb
              </a>
            </div>
          </section>

          <!-- 季 (Seasons for TV) -->
          <section v-if="detail.media === 'tv' && detail.seasons?.length" class="mp-sec">
            <h2 class="mp-sec-title">季</h2>
            <div class="mp-season-list">
              <div
                v-for="s in detail.seasons"
                :key="s.season_number"
                class="mp-season-block"
              >
                <div class="mp-season-row" @click="toggleExpandSeason(s)">
                  <div class="mp-season-left">
                    <strong class="mp-season-name">{{ s.name }}</strong>
                    <span class="mp-season-ep-pill">{{ s.episode_count }}集</span>
                    <n-tag v-if="s.subscribed && s.storage_name" size="tiny" type="primary" :bordered="false">
                      {{ s.storage_name }}
                    </n-tag>
                    <span v-if="s.best_title" class="mp-season-best-hint" :title="s.best_title">
                      ✓ 已匹配转存 {{ s.downloaded_count ? `${s.downloaded_count} 集正片：` : '：' }}{{ s.best_title }}
                    </span>
                  </div>

                  <div class="mp-season-right">
                    <span
                      class="mp-season-status"
                      :class="{
                        done: s.transfer_status === 'success',
                        busy: s._busy || queuedTransferStatus(s)
                      }"
                      :title="transferErrorText(s)"
                    >
                      {{ seasonStatus(s) }}
                    </span>

                    <!-- Heart Subscribe Button -->
                    <button
                      type="button"
                      class="mp-season-heart"
                      :class="{ active: s.subscribed, busy: s._busy }"
                      :title="s.subscribed ? '已订阅（点击取消）' : '订阅本季并自动从 PanSou 优选转存至夸克网盘'"
                      :disabled="s._busy"
                      @click.stop="onToggleSeasonSubscribe(s)"
                    >
                      <svg v-if="!s._busy" viewBox="0 0 24 24" width="20" height="20">
                        <path
                          v-if="s.subscribed"
                          fill="#ef4444"
                          d="m12 21.35l-1.45-1.32C5.4 15.36 2 12.27 2 8.5C2 5.41 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.08C13.09 3.81 14.76 3 16.5 3C19.58 3 22 5.41 22 8.5c0 3.77-3.4 6.86-8.55 11.53L12 21.35Z"
                        />
                        <path
                          v-else
                          fill="#f59e0b"
                          d="m12.1 18.55l-.1.1l-.11-.1C7.14 14.24 4 11.39 4 8.5C4 6.5 5.5 5 7.5 5c1.54 0 3.04 1 3.57 2.36h1.86C13.46 6 14.96 5 16.5 5c2 0 3.5 1.5 3.5 3.5c0 2.89-3.14 5.74-7.9 10.05M16.5 3c-1.74 0-3.41.81-4.5 2.08C10.91 3.81 9.24 3 7.5 3C4.42 3 2 5.41 2 8.5c0 3.77 3.4 6.86 8.55 11.53L12 21.35l1.45-1.32C18.6 15.36 22 12.27 22 8.5C22 5.41 19.58 3 16.5 3Z"
                        />
                      </svg>
                      <span v-else class="mp-season-spinner"></span>
                    </button>

                    <svg
                      class="mp-season-chevron"
                      :class="{ open: expandedSeason === s.season_number }"
                      viewBox="0 0 24 24"
                      width="18"
                      height="18"
                    >
                      <path fill="currentColor" d="M7.41 8.58L12 13.17l4.59-4.59L18 10l-6 6l-6-6l1.41-1.42Z"/>
                    </svg>
                  </div>
                </div>

                <!-- Expanded Episodes -->
                <div v-if="expandedSeason === s.season_number" class="mp-ep-panel">
                  <div v-if="s._loadingEps" class="mp-ep-loading">正在加载剧集列表...</div>
                  <div v-else-if="s._episodes?.length" class="mp-ep-list">
                    <div
                      v-for="ep in s._episodes"
                      :key="ep.episode_number"
                      class="mp-ep-row"
                      :class="{ unaired: ep.aired === false }"
                    >
                      <span class="mp-ep-num">E{{ String(ep.episode_number).padStart(2, '0') }}</span>
                      <div class="mp-ep-info">
                        <div class="mp-ep-title">{{ ep.name }}</div>
                        <div v-if="ep.overview" class="mp-ep-desc">{{ ep.overview }}</div>
                        <div v-if="ep.cloud_file" class="mp-ep-cloud-file" :title="ep.cloud_file">
                          ✓ 云盘正片：{{ ep.cloud_file }}
                        </div>
                      </div>
                      <div class="mp-ep-right">
                        <span v-if="ep.downloaded" class="mp-ep-badge downloaded" :title="ep.cloud_file">已转存</span>
                        <span v-else-if="ep.aired === false" class="mp-ep-badge unaired">未播出</span>
                        <span v-else class="mp-ep-badge aired">已播出</span>
                        <span class="mp-ep-date">{{ ep.air_date || '' }}</span>
                      </div>
                    </div>
                  </div>
                  <div v-else class="mp-ep-loading">暂无分集详情</div>
                </div>
              </div>
            </div>
          </section>

          <!-- 演员阵容 -->
          <section v-if="detail.cast?.length" class="mp-sec">
            <div class="mp-cast-header">
              <h2 class="mp-sec-title with-bar">演员阵容</h2>
              <span class="mp-more-link" @click="showAllCast = !showAllCast">
                {{ showAllCast ? '收起' : '更多 ›' }}
              </span>
            </div>
            <div class="mp-cast-grid">
              <div
                v-for="c in (showAllCast ? detail.cast : detail.cast.slice(0, 6))"
                :key="c.id"
                class="mp-cast-card"
              >
                <img v-if="c.profile" :src="c.profile" :alt="c.name" class="mp-cast-avatar" loading="lazy" />
                <div v-else class="mp-cast-avatar fallback">{{ (c.name || '').slice(0, 1) }}</div>
                <div class="mp-cast-name" :title="c.name">{{ c.name }}</div>
                <div class="mp-cast-role" :title="c.character">{{ c.character }}</div>
              </div>
            </div>
          </section>
        </div>

        <!-- Right Info Box matching Screenshot 2 -->
        <aside class="mp-info-aside">
          <div class="mp-info-box">
            <div class="mp-stars-row">
              <span
                v-for="n in 10"
                :key="n"
                class="mp-star"
                :class="{ filled: n <= Math.round(detail.vote || 0) }"
              >
                {{ n <= Math.round(detail.vote || 0) ? '★' : '☆' }}
              </span>
            </div>
            <div class="mp-info-row">
              <span>ID</span>
              <strong>{{ detail.id }}</strong>
            </div>
            <div class="mp-info-row">
              <span>原始标题</span>
              <strong>{{ detail.original_title || detail.title }}</strong>
            </div>
            <div class="mp-info-row">
              <span>状态</span>
              <strong>{{ detail.status }}</strong>
            </div>
            <div class="mp-info-row">
              <span>上映日期</span>
              <strong>☁ {{ detail.release_date }}</strong>
            </div>
            <div class="mp-info-row">
              <span>原始语言</span>
              <strong>{{ detail.original_language }}</strong>
            </div>
            <div class="mp-info-row">
              <span>出品国家</span>
              <strong>{{ detail.origin_country }}</strong>
            </div>
            <div class="mp-info-row">
              <span>制作公司</span>
              <strong class="mp-company-val">
                <div v-for="(comp, ci) in (detail.production_companies?.length ? detail.production_companies : ['—'])" :key="ci">
                  {{ comp }}
                </div>
              </strong>
            </div>
          </div>
        </aside>
      </div>
    </div>

    <SubscribeDriveModal
      v-model:show="driveModal.show"
      :title="detail.title"
      :year="detail.year"
      :media-type="detail.media === 'movie' ? 'movie' : 'tv'"
      :season="driveModal.season"
      @confirm="onConfirmDriveSubscribe"
    />
  </n-spin>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NSpin, NTag, useMessage } from 'naive-ui'
import { api, createTransferPoller, isTransferActive, queuedTransferStatus, transferErrorText, transferStatusInfo } from '../api'
import SubscribeDriveModal from '../components/SubscribeDriveModal.vue'

const route = useRoute()
const router = useRouter()
const message = useMessage()

const loading = ref(false)
const heroSubBusy = ref(false)
const showAllCast = ref(false)
const expandedSeason = ref<number | null>(null)
const driveModal = reactive<{ show: boolean; season: number; targetSeason: any | null }>({
  show: false,
  season: -1,
  targetSeason: null
})
const detail = reactive<any>({
  id: 0,
  media: 'tv',
  title: '',
  original_title: '',
  year: '',
  release_date: '',
  status: '',
  original_language: '',
  origin_country: '',
  production_companies: [],
  runtime: 0,
  genres: [],
  vote: 0,
  overview: '',
  poster: '',
  backdrop: '',
  directors: [],
  cast: [],
  seasons: [],
  external_ids: {},
  transfer_status: '',
  transfer_error: '',
  recovering: false,
  subscribed: false
})
let progressRequest: AbortController | undefined
let detailRequest: AbortController | undefined
let disposed = false
const progressPoller = createTransferPoller(() => { void refreshProgress() })

const subscribedSeasonCount = computed(() => {
  if (detail.media !== 'tv') return detail.subscribed ? 1 : 0
  return (detail.seasons || []).filter((s: any) => s.subscribed).length
})

const heroTransfer = computed(() => {
  if (!detail.subscribed || (detail.media === 'tv' && detail.seasons?.length)) return
  return transferStatusInfo(detail.transfer_status)
})

function seasonStatus(season: any) {
  if (season._busy) return '正在提交...'
  if (season.transfer_status === 'success' && season.downloaded_count) return `已转存 ${season.downloaded_count} 集`
  return transferStatusInfo(season.transfer_status)?.label ?? (season.subscribed ? '监控中' : '缺失')
}

function progressTargets() {
  return detail.media === 'tv' && detail.seasons?.length ? detail.seasons : [detail]
}

function scheduleProgress() {
  if (!disposed && !loading.value && !progressRequest) {
    progressPoller.schedule(progressTargets().some((target: any) => target.subscribed && isTransferActive(target)))
  }
}

async function refreshProgress() {
  const request = new AbortController()
  progressRequest = request
  try {
    const { items } = await api.subs(request.signal)
    if (request.signal.aborted) return
    for (const target of progressTargets()) {
      if (!target.subscribed || !target.sub_id || target._busy || heroSubBusy.value) continue
      const current = items.find(item => item.id === target.sub_id)
      if (!current) {
        Object.assign(target, { subscribed: false, transfer_status: '', transfer_error: '', recovering: false })
        continue
      }
      const countChanged = current.new_count !== target.downloaded_count
      const finished = isTransferActive(target) && !isTransferActive(current)
      Object.assign(target, {
        transfer_status: current.transfer_status,
        transfer_error: current.transfer_error,
        recovering: current.recovering,
        best_title: current.best_title,
        best_url: current.best_url,
        downloaded_count: current.new_count
      })
      if ((countChanged || finished) && target.season_number === expandedSeason.value) {
        void loadSeasonEpisodes(target)
      }
    }
  } catch {
    // The next poll can refresh the last known progress.
  } finally {
    if (!request.signal.aborted) {
      progressRequest = undefined
      scheduleProgress()
    }
  }
}

async function loadDetail() {
  const id = route.query.media_id || route.query.id
  const rawType = (route.query.type as string) || (route.query.media as string) || 'tv'
  const media = rawType === '电影' || rawType === 'movie' ? 'movie' : 'tv'
  if (!id) return
  progressPoller.reset()
  progressRequest?.abort()
  progressRequest = undefined
  detailRequest?.abort()
  const request = new AbortController()
  detailRequest = request
  loading.value = true
  expandedSeason.value = null
  try {
    const d = await api.tmdbDetail(media, String(id), request.signal)
    if (!request.signal.aborted) Object.assign(detail, { transfer_status: '', transfer_error: '', recovering: false }, d)
  } catch (e: any) {
    if (!request.signal.aborted) message.error(e.message || '加载媒体详情失败')
  } finally {
    if (!request.signal.aborted) {
      loading.value = false
      detailRequest = undefined
      scheduleProgress()
    }
  }
}

function goPansouSearch(extra = '') {
  const kw = extra ? `${detail.title} ${extra}` : detail.title
  router.push({ path: '/discover', query: { kw, mode: 'pansou' } })
}

async function onToggleSeasonSubscribe(s: any) {
  if (s._busy) return
  if (s.subscribed) {
    s._busy = true
    try {
      await api.mediaSubscribe({
        tmdb_id: detail.id,
        media_type: 'tv',
        title: detail.title,
        season: s.season_number,
        unsubscribe: true
      })
      s.subscribed = false
      s.transfer_status = ''
      s.transfer_error = ''
      s.best_title = ''
      s.recovering = false
      message.info(`已取消订阅「${detail.title} ${s.name}」`)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      s._busy = false
      scheduleProgress()
    }
    return
  }

  driveModal.targetSeason = s
  driveModal.season = s.season_number
  driveModal.show = true
}

async function submitSeasonSubscribe(s: any, opts: { storage_id: string; save_dir?: string }) {
  s._busy = true
  try {
    const res = await api.mediaSubscribe({
      tmdb_id: detail.id,
      media_type: 'tv',
      title: detail.title,
      year: detail.year,
      season: s.season_number,
      poster: detail.poster,
      backdrop: detail.backdrop,
      vote: detail.vote,
      overview: detail.overview,
      storage_id: opts.storage_id,
      ...(opts.save_dir ? { save_dir: opts.save_dir } : {})
    })
    s.subscribed = res.subscribed !== false
    s.sub_id = res.sub_id
    s.storage_id = (res as any).storage_id || opts.storage_id
    s.storage_name = (res as any).storage_name || ''
    s.transfer_error = res.transfer_error || res.error || ''
    const queuedStatus = queuedTransferStatus(res)
    if (queuedStatus) {
      s.transfer_status = queuedStatus
      message.info(transferStatusInfo(queuedStatus).label)
    } else if (res.transferred && res.best) {
      s.transfer_status = 'success'
      s.best_title = res.best.title
      s.best_url = res.best.url
      s.downloaded_count = res.best.file_count || 0
      const cntTxt = res.best.file_count ? `（已精确匹配并保留 ${res.best.file_count} 集已播正片，过滤无关文件）` : ''
      message.success(`已为您优选「${res.best.title}」并转存至云盘 ${res.best.save_dir}${cntTxt}`)
      if (expandedSeason.value === s.season_number || s._episodes) {
        try {
          const d = await api.tmdbSeason(detail.id, s.season_number)
          s._episodes = d.episodes || []
          if (Array.isArray(d.episodes) && d.episodes.length) s.episode_count = d.episodes.length
          if (d.downloaded_count) s.downloaded_count = d.downloaded_count
        } catch {}
      }
    } else {
      s.transfer_status = res.transfer_status || 'pending'
      message.warning(`已加入订阅，暂未匹配到可用链接（${res.error || '后台将定时重试'}）`)
    }
  } catch (e: any) {
    message.error(e.message || '订阅转存失败')
  } finally {
    s._busy = false
    scheduleProgress()
  }
}

async function onHeroSubscribe() {
  if (detail.media === 'tv' && detail.seasons?.length) {
    // Pick the latest regular season (> 0) or first season
    const regular = detail.seasons.filter((s: any) => s.season_number > 0)
    const target = regular.length ? regular[regular.length - 1] : detail.seasons[0]
    await onToggleSeasonSubscribe(target)
    return
  }

  if (heroSubBusy.value) return
  if (detail.subscribed) {
    heroSubBusy.value = true
    try {
      await api.mediaSubscribe({
        tmdb_id: detail.id,
        media_type: detail.media,
        title: detail.title,
        season: -1,
        unsubscribe: true
      })
      detail.subscribed = false
      detail.transfer_status = ''
      detail.transfer_error = ''
      detail.recovering = false
      message.info(`已取消订阅「${detail.title}」`)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      heroSubBusy.value = false
      scheduleProgress()
    }
    return
  }

  driveModal.targetSeason = null
  driveModal.season = -1
  driveModal.show = true
}

async function onConfirmDriveSubscribe(opts: { storage_id: string; save_dir?: string }) {
  if (driveModal.targetSeason) {
    await submitSeasonSubscribe(driveModal.targetSeason, opts)
    return
  }
  await submitHeroSubscribe(opts)
}

async function submitHeroSubscribe(opts: { storage_id: string; save_dir?: string }) {
  heroSubBusy.value = true
  try {
    const res = await api.mediaSubscribe({
      tmdb_id: detail.id,
      media_type: detail.media,
      title: detail.title,
      year: detail.year,
      season: -1,
      poster: detail.poster,
      backdrop: detail.backdrop,
      vote: detail.vote,
      overview: detail.overview,
      storage_id: opts.storage_id,
      ...(opts.save_dir ? { save_dir: opts.save_dir } : {})
    })
    detail.subscribed = res.subscribed !== false
    detail.sub_id = res.sub_id
    detail.storage_id = (res as any).storage_id || opts.storage_id
    detail.storage_name = (res as any).storage_name || ''
    detail.transfer_error = res.transfer_error || res.error || ''
    const queuedStatus = queuedTransferStatus(res)
    if (queuedStatus) {
      detail.transfer_status = queuedStatus
      message.info(transferStatusInfo(queuedStatus).label)
    } else if (res.transferred && res.best) {
      detail.transfer_status = 'success'
      message.success(`已为您优选「${res.best.title}」并成功转存至云盘 ${res.best.save_dir}`)
    } else {
      detail.transfer_status = res.transfer_status || 'pending'
      message.warning(`已加入订阅（${res.error || '后台将自动搜索重试'}）`)
    }
  } catch (e: any) {
    message.error(e.message)
  } finally {
    heroSubBusy.value = false
    scheduleProgress()
  }
}

async function toggleExpandSeason(s: any) {
  if (expandedSeason.value === s.season_number) {
    expandedSeason.value = null
    return
  }
  expandedSeason.value = s.season_number
  await loadSeasonEpisodes(s)
}

async function loadSeasonEpisodes(s: any) {
  s._loadingEps = true
  try {
    const d = await api.tmdbSeason(detail.id, s.season_number)
    s._episodes = d.episodes || []
    if (Array.isArray(d.episodes) && d.episodes.length) {
      s.episode_count = d.episodes.length
    }
    if (typeof d.downloaded_count === 'number') {
      s.downloaded_count = d.downloaded_count
    }
  } catch {
    s._episodes = []
  } finally {
    s._loadingEps = false
  }
}

onMounted(loadDetail)
watch(() => [route.query.media_id, route.query.id, route.query.type, route.query.media], loadDetail)
onBeforeUnmount(() => {
  disposed = true
  progressPoller.reset()
  progressRequest?.abort()
  detailRequest?.abort()
})
</script>

<style scoped>
.mp-detail-page {
  padding-bottom: 40px;
}

/* Hero Banner */
.mp-hero {
  position: relative;
  min-height: 300px;
  border-radius: 16px 16px 0 0;
  overflow: hidden;
  display: flex;
  align-items: flex-end;
  padding: 28px 24px 18px;
}

.mp-hero-backdrop {
  position: absolute;
  inset: 0;
  background-size: cover;
  background-position: center 20%;
}

.mp-hero-gradient {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    180deg,
    rgba(244, 246, 252, 0.05) 0%,
    rgba(244, 246, 252, 0.25) 48%,
    rgba(244, 246, 252, 0.85) 84%,
    #f4f6fc 100%
  );
}

.mp-hero-inner {
  position: relative;
  z-index: 2;
  width: 100%;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
}

.mp-hero-left {
  display: flex;
  align-items: flex-end;
  gap: 22px;
}

.mp-hero-poster {
  width: 162px;
  height: 243px;
  border-radius: 12px;
  object-fit: cover;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.28);
  flex-shrink: 0;
  background: #2e263d;
}
.mp-hero-poster.fallback {
  display: grid;
  place-items: center;
  color: #fff;
  font-size: 30px;
  font-weight: 700;
}

.mp-hero-meta {
  padding-bottom: 6px;
}

.mp-hero-title {
  margin: 0;
  font-size: 28px;
  font-weight: 800;
  color: #181523;
  text-shadow: 0 1px 10px rgba(255, 255, 255, 0.7);
}

.mp-hero-year {
  font-size: 16px;
  font-weight: 700;
  margin-left: 4px;
}

.mp-hero-sub {
  margin-top: 6px;
  font-size: 13.5px;
  font-weight: 500;
  color: #3b354a;
}

.mp-hero-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 6px;
}

.mp-hero-btn {
  border: 0;
  height: 36px;
  padding: 0 16px;
  border-radius: 999px;
  font-size: 13px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  backdrop-filter: blur(8px);
  transition: transform 0.15s ease, filter 0.15s ease;
}
.mp-hero-btn:hover {
  transform: translateY(-1px);
  filter: brightness(0.96);
}
.btn-purple {
  background: rgba(59, 99, 246, 0.2);
  color: #1e3a9e;
}
.btn-blue {
  background: rgba(6, 182, 212, 0.18);
  color: #0e7490;
}
.btn-orange {
  background: rgba(245, 158, 11, 0.22);
  color: #b45309;
}

/* Main Body */
.mp-detail-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 28px;
  padding: 8px 6px 0;
  align-items: start;
}

.mp-sec {
  margin-bottom: 26px;
}

.mp-sec-title {
  margin: 0 0 10px;
  font-size: 18px;
  font-weight: 700;
  color: #1f1c2e;
}
.mp-sec-title.with-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 0;
}
.mp-sec-title.with-bar::before {
  content: "";
  width: 3px;
  height: 16px;
  border-radius: 2px;
  background: #3b63f6;
}

.mp-overview {
  margin: 0;
  font-size: 14px;
  line-height: 1.75;
  color: #3b354a;
}

.mp-crew-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 16px;
  margin-top: 18px;
}
.mp-crew-job {
  font-size: 13px;
  font-weight: 700;
  color: #1f1c2e;
}
.mp-crew-name {
  font-size: 13.5px;
  color: #4b465c;
  margin-top: 3px;
}

.mp-ext-links {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 18px;
}
.mp-ext-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 4px 12px;
  border-radius: 999px;
  border: 1px solid #d0d4df;
  background: transparent;
  color: #3b354a;
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
  transition: background 0.15s ease;
}
.mp-ext-pill:hover {
  background: #e9ebf2;
}

/* Seasons List */
.mp-season-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mp-season-block {
  background: #f1f2f7;
  border-radius: 10px;
  box-shadow: 0 1px 4px rgba(20, 20, 40, 0.05);
  overflow: hidden;
}

.mp-season-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 13px 18px;
  cursor: pointer;
  transition: background 0.15s ease;
}
.mp-season-row:hover {
  background: #ebedf4;
}

.mp-season-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.mp-season-name {
  font-size: 14px;
  font-weight: 700;
  color: #1f1c2e;
}

.mp-season-ep-pill {
  background: #d5d7df;
  color: #2e263d;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
}

.mp-season-best-hint {
  font-size: 12px;
  color: #16a34a;
  font-weight: 500;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 360px;
}

.mp-season-right {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}

.mp-season-status {
  background: #d5d7df;
  color: #1f1c2e;
  font-size: 12px;
  font-weight: 600;
  padding: 3px 11px;
  border-radius: 999px;
}
.mp-season-status.done {
  background: #dcfce7;
  color: #15803d;
}
.mp-season-status.busy {
  background: #ebf0ff;
  color: #2546d4;
}

.mp-season-heart {
  border: 0;
  background: transparent;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: transform 0.15s ease, background 0.15s ease;
}
.mp-season-heart:hover {
  background: rgba(239, 68, 68, 0.1);
  transform: scale(1.12);
}

.mp-season-spinner {
  width: 16px;
  height: 16px;
  border: 2px solid #cbd5e1;
  border-top-color: #3b63f6;
  border-radius: 50%;
  animation: mp-spin 0.75s linear infinite;
}

.mp-season-chevron {
  color: #4b465c;
  transition: transform 0.2s ease;
}
.mp-season-chevron.open {
  transform: rotate(180deg);
}

/* Episodes Panel */
.mp-ep-panel {
  border-top: 1px solid #e2e4ec;
  background: #f8f9fc;
  padding: 10px 18px;
}
.mp-ep-loading {
  font-size: 12.5px;
  color: #8a8d93;
  padding: 8px 0;
}
.mp-ep-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 280px;
  overflow-y: auto;
}
.mp-ep-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px dashed #e5e7ef;
  font-size: 13px;
}
.mp-ep-row.unaired {
  opacity: 0.62;
}
.mp-ep-num {
  font-weight: 700;
  color: #2546d4;
  min-width: 34px;
}
.mp-ep-info {
  flex: 1;
  min-width: 0;
}
.mp-ep-title {
  font-weight: 600;
  color: #2e263d;
}
.mp-ep-desc {
  font-size: 12px;
  color: #8a8d93;
  margin-top: 2px;
}
.mp-ep-cloud-file {
  font-size: 11.5px;
  color: #15803d;
  margin-top: 3px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mp-ep-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.mp-ep-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
}
.mp-ep-badge.downloaded {
  background: #dcfce7;
  color: #15803d;
}
.mp-ep-badge.aired {
  background: #fef3c7;
  color: #b45309;
}
.mp-ep-badge.unaired {
  background: #e5e7eb;
  color: #6b7280;
}
.mp-ep-date {
  font-size: 11.5px;
  color: #8a8d93;
  min-width: 68px;
  text-align: right;
}

/* Cast */
.mp-cast-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}
.mp-more-link {
  font-size: 13px;
  color: #2546d4;
  cursor: pointer;
  font-weight: 500;
}
.mp-cast-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(110px, 1fr));
  gap: 14px;
}
.mp-cast-card {
  background: #ffffff;
  border-radius: 12px;
  padding: 10px;
  text-align: center;
  box-shadow: 0 2px 10px rgba(20, 20, 40, 0.04);
}
.mp-cast-avatar {
  width: 68px;
  height: 68px;
  border-radius: 50%;
  object-fit: cover;
  margin: 0 auto 8px;
  display: block;
  background: #ebf0ff;
}
.mp-cast-avatar.fallback {
  display: grid;
  place-items: center;
  color: #2546d4;
  font-weight: 700;
  font-size: 20px;
}
.mp-cast-name {
  font-size: 12.5px;
  font-weight: 600;
  color: #2e263d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mp-cast-role {
  font-size: 11px;
  color: #8a8d93;
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Right Info Box matching Screenshot 2 */
.mp-info-box {
  border: 1px solid #a0a6b2;
  border-radius: 10px;
  overflow: hidden;
  background: rgba(255, 255, 255, 0.35);
}

.mp-stars-row {
  display: flex;
  justify-content: center;
  gap: 4px;
  padding: 12px 14px;
  border-bottom: 1px solid #d5d8e0;
}
.mp-star {
  font-size: 18px;
  color: #9ca3af;
}
.mp-star.filled {
  color: #f59e0b;
}

.mp-info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 14px;
  font-size: 12.5px;
  color: #3b354a;
}
.mp-info-row + .mp-info-row {
  border-top: 1px solid #d5d8e0;
}
.mp-info-row strong {
  color: #1f1c2e;
  font-weight: 700;
  text-align: right;
}
.mp-company-val {
  line-height: 1.4;
}

@keyframes mp-spin {
  to { transform: rotate(360deg); }
}

@media (max-width: 960px) {
  .mp-detail-body {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .mp-hero {
    min-height: 210px;
    padding: 16px 14px 14px;
    border-radius: 14px 14px 0 0;
  }

  .mp-hero-inner {
    gap: 14px;
  }

  .mp-hero-left {
    gap: 14px;
    align-items: flex-end;
    width: 100%;
  }

  .mp-hero-poster {
    width: 104px;
    height: 156px;
    border-radius: 10px;
  }

  .mp-hero-meta {
    flex: 1;
    min-width: 0;
    padding-bottom: 2px;
  }

  .mp-hero-title {
    font-size: 20px;
    line-height: 1.25;
    overflow-wrap: anywhere;
  }

  .mp-hero-year {
    font-size: 14px;
  }

  .mp-hero-sub {
    font-size: 12.5px;
  }

  .mp-hero-actions {
    flex-wrap: wrap;
    width: 100%;
    gap: 8px;
    padding-bottom: 0;
  }

  .mp-hero-btn {
    height: 34px;
    padding: 0 13px;
    font-size: 12.5px;
  }

  .mp-detail-body {
    gap: 18px;
    padding: 8px 2px 0;
  }

  .mp-sec {
    margin-bottom: 20px;
  }

  .mp-crew-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }

  .mp-season-row {
    flex-wrap: wrap;
    padding: 12px;
    gap: 8px;
  }

  .mp-season-left {
    flex: 1 1 180px;
    flex-wrap: wrap;
    gap: 6px;
  }

  .mp-season-best-hint {
    max-width: 100%;
    flex-basis: 100%;
  }

  .mp-season-right {
    margin-left: auto;
    gap: 8px;
  }

  .mp-ep-panel {
    padding: 8px 12px;
  }

  .mp-ep-row {
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 4px 10px;
  }

  .mp-ep-right {
    width: 100%;
    padding-left: 44px;
    justify-content: flex-start;
  }

  .mp-ep-date {
    min-width: 0;
    text-align: left;
  }

  .mp-cast-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
}
</style>
