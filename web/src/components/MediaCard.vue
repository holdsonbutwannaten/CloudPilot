<template>
  <div class="mp-media-card" :class="{ 'no-poster': !item.poster }" @click="goDetail">
    <img
      v-if="item.poster"
      :src="item.poster"
      :alt="item.title"
      class="mp-poster-img"
      loading="lazy"
    />
    <div v-else class="mp-poster-fallback">
      <svg v-if="item.media === 'tv'" viewBox="0 0 24 24" width="46" height="46" class="mp-fallback-icon">
        <path fill="currentColor" d="M21 6h-7.59l3.29-3.29L16 2l-4 4l-4-4l-.71.71L10.59 6H3a2 2 0 0 0-2 2v12c0 1.1.9 2 2 2h18c1.1 0 2-.9 2-2V8a2 2 0 0 0-2-2m0 14H3V8h18v12Z"/>
      </svg>
      <svg v-else viewBox="0 0 24 24" width="46" height="46" class="mp-fallback-icon">
        <path fill="currentColor" d="M18 4l2 4h-3l-2-4h-2l2 4h-3l-2-4H8l2 4H7L5 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V4h-4Z"/>
      </svg>
    </div>

    <!-- Always-visible Top Badges -->
    <div v-if="item.poster" class="mp-top-badges">
      <span class="mp-type-pill">{{ item.media === 'tv' ? '电视剧' : '电影' }}</span>
      <span v-if="item.vote" class="mp-vote-pill">{{ item.vote }}</span>
    </div>

    <!-- Always-visible Bottom-Right Source Corner Icon (hidden on hover) -->
    <div v-if="item.poster" class="mp-source-corner" :class="item.source || 'tmdb'">
      <svg v-if="item.source === 'bangumi' || item.source === 'anilist'" viewBox="0 0 24 24" width="12" height="12">
        <path fill="currentColor" d="M21 6h-7.59l3.29-3.29L16 2l-4 4l-4-4l-.71.71L10.59 6H3a2 2 0 0 0-2 2v12c0 1.1.9 2 2 2h18c1.1 0 2-.9 2-2V8a2 2 0 0 0-2-2m0 14H3V8h18v12Z"/>
      </svg>
      <span v-else class="mp-source-txt">T</span>
    </div>

    <!-- Hover / No-Poster / Subscribed Overlay -->
    <div
      class="mp-poster-overlay"
      :class="{
        'always-show': !item.poster,
        'is-subscribed': subscribed || busy
      }"
    >
      <div class="mp-overlay-top">
        <span v-if="!item.poster" class="mp-type-pill">{{ item.media === 'tv' ? '电视剧' : '电影' }}</span>
        <span v-else></span>
        <span v-if="!item.poster && item.vote" class="mp-vote-pill">{{ item.vote }}</span>
      </div>

      <div class="mp-overlay-bottom">
        <div class="mp-meta-year">{{ item.year || '' }}</div>
        <div class="mp-meta-title" :title="item.title">{{ item.title }}</div>
        <div class="mp-meta-desc">{{ item.overview || '暂无简介' }}</div>
        <div v-if="subscribed && status" class="mp-meta-status" :title="statusError">
          {{ status.label }}
        </div>

        <div class="mp-overlay-actions">
          <button
            type="button"
            class="mp-card-act-btn"
            title="搜索网盘资源 (PanSou)"
            @click.stop="onDirectSearch"
          >
            <svg viewBox="0 0 24 24" width="17" height="17">
              <path fill="currentColor" d="M9.5 3A6.5 6.5 0 0 1 16 9.5c0 1.61-.59 3.09-1.56 4.23l.27.27h.79l5 5l-1.5 1.5l-5-5v-.79l-.27-.27A6.516 6.516 0 0 1 9.5 16A6.5 6.5 0 0 1 3 9.5A6.5 6.5 0 0 1 9.5 3m0 2C7 5 5 7 5 9.5S7 14 9.5 14S14 12 14 9.5S12 5 9.5 5Z"/>
            </svg>
          </button>

          <button
            type="button"
            class="mp-card-act-btn heart-btn"
            :class="{ active: subscribed, spinning: busy }"
            :title="subscribed ? '已订阅（点击取消）' : '选择目标网盘订阅并自动优选转存'"
            :disabled="busy"
            @click.stop="onToggleSubscribe"
          >
            <svg v-if="!busy" viewBox="0 0 24 24" width="19" height="19">
              <path
                v-if="subscribed"
                fill="#ef4444"
                d="m12 21.35l-1.45-1.32C5.4 15.36 2 12.27 2 8.5C2 5.41 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.08C13.09 3.81 14.76 3 16.5 3C19.58 3 22 5.41 22 8.5c0 3.77-3.4 6.86-8.55 11.53L12 21.35Z"
              />
              <path
                v-else
                fill="currentColor"
                d="m12.1 18.55l-.1.1l-.11-.1C7.14 14.24 4 11.39 4 8.5C4 6.5 5.5 5 7.5 5c1.54 0 3.04 1 3.57 2.36h1.86C13.46 6 14.96 5 16.5 5c2 0 3.5 1.5 3.5 3.5c0 2.89-3.14 5.74-7.9 10.05M16.5 3c-1.74 0-3.41.81-4.5 2.08C10.91 3.81 9.24 3 7.5 3C4.42 3 2 5.41 2 8.5c0 3.77 3.4 6.86 8.55 11.53L12 21.35l1.45-1.32C18.6 15.36 22 12.27 22 8.5C22 5.41 19.58 3 16.5 3Z"
              />
            </svg>
            <span v-else class="mp-mini-spinner"></span>
          </button>
        </div>
      </div>
    </div>

    <SubscribeDriveModal
      v-model:show="showDriveModal"
      :title="item.title || ''"
      :year="item.year || ''"
      :media-type="item.media === 'movie' ? 'movie' : 'tv'"
      :season="item.season ?? (item.media === 'tv' ? 1 : -1)"
      @confirm="onConfirmDrive"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useMessage } from 'naive-ui'
import { api, queuedTransferStatus, transferErrorText, transferStatusInfo, type TransferStatus } from '../api'
import SubscribeDriveModal from './SubscribeDriveModal.vue'

const props = defineProps<{
  item: any
}>()

const emit = defineEmits<{
  (e: 'search', item: any): void
  (e: 'subscribed', item: any): void
}>()

const router = useRouter()
const message = useMessage()
const subscribed = ref(Boolean(props.item?.subscribed))
const busy = ref(false)
const showDriveModal = ref(false)
const transferStatus = ref<TransferStatus | ''>(props.item?.transfer_status || '')
const transferError = ref(props.item?.transfer_error || '')
const status = computed(() => transferStatusInfo(transferStatus.value))
const statusError = computed(() =>
  transferErrorText({ transfer_status: transferStatus.value, transfer_error: transferError.value })
)

watch(
  [() => props.item?.subscribed, () => props.item?.transfer_status, () => props.item?.transfer_error],
  ([isSubscribed, newStatus, newError]) => {
    subscribed.value = Boolean(isSubscribed)
    transferStatus.value = newStatus || ''
    transferError.value = newError || ''
  }
)

function goDetail() {
  const it = props.item
  if (!it?.id) return
  router.push({
    path: '/media',
    query: {
      media_source: 'themoviedb',
      media_id: String(it.id),
      title: it.title || '',
      year: it.year || '',
      type: it.media === 'tv' ? '电视剧' : '电影'
    }
  })
}

function onDirectSearch() {
  emit('search', props.item)
  router.push({
    path: '/discover',
    query: { kw: props.item.title, mode: 'pansou' }
  })
}

async function onToggleSubscribe() {
  if (busy.value) return
  const it = props.item
  const season = it.season ?? (it.media === 'tv' ? 1 : -1)
  if (subscribed.value) {
    busy.value = true
    try {
      await api.mediaSubscribe({
        tmdb_id: it.id || 0,
        media_type: it.media || 'tv',
        title: it.title,
        season,
        unsubscribe: true
      })
      subscribed.value = false
      transferStatus.value = ''
      transferError.value = ''
      message.info(`已取消订阅「${it.title}」`)
      emit('subscribed', it)
    } catch (e: any) {
      message.error(e.message)
    } finally {
      busy.value = false
    }
    return
  }

  showDriveModal.value = true
}

async function onConfirmDrive(opts: { storage_id: string; save_dir?: string }) {
  const it = props.item
  const season = it.season ?? (it.media === 'tv' ? 1 : -1)
  busy.value = true
  try {
    const res = await api.mediaSubscribe({
      tmdb_id: it.id || 0,
      media_type: it.media || 'tv',
      title: it.title,
      year: it.year || '',
      season,
      poster: it.poster || '',
      backdrop: it.backdrop || '',
      vote: it.vote || 0,
      overview: it.overview || '',
      storage_id: opts.storage_id,
      ...(opts.save_dir ? { save_dir: opts.save_dir } : {})
    })
    subscribed.value = res.subscribed !== false
    transferError.value = res.transfer_error || res.error || ''
    const queuedStatus = queuedTransferStatus(res)
    if (queuedStatus) {
      transferStatus.value = queuedStatus
      message.info(transferStatusInfo(queuedStatus).label)
    } else if (res.transferred && res.best) {
      transferStatus.value = 'success'
      message.success(`已为您优选「${res.best.title}」并自动转存至云盘 ${res.best.save_dir}`)
    } else {
      transferStatus.value = res.transfer_status || 'pending'
      message.warning(`已加入订阅，暂未找到可用链接（${res.error || '稍后后台自动重试'}）`)
    }
    emit('subscribed', it)
  } catch (e: any) {
    message.error(e.message || '订阅失败')
  } finally {
    busy.value = false
  }
}
</script>

<style scoped>
.mp-media-card {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 12px;
  overflow: hidden;
  background: #222530;
  cursor: pointer;
  box-shadow: 0 3px 12px rgba(20, 20, 40, 0.12);
  transition: transform 0.22s ease, box-shadow 0.22s ease;
  user-select: none;
}

.mp-media-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 10px 24px rgba(20, 20, 40, 0.22);
}

.mp-poster-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  transition: transform 0.35s ease;
}

.mp-media-card:hover .mp-poster-img {
  transform: scale(1.04);
}

.mp-poster-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: linear-gradient(180deg, #b8bac2 0%, #5c5f6b 46%, #1f2129 100%);
  color: rgba(255, 255, 255, 0.22);
}

.mp-fallback-icon {
  transform: translateY(-22px);
}

/* Always-visible top badges */
.mp-top-badges {
  position: absolute;
  top: 8px;
  left: 8px;
  right: 8px;
  z-index: 3;
  display: flex;
  align-items: center;
  justify-content: space-between;
  pointer-events: none;
}

.mp-type-pill {
  background: rgba(15, 18, 28, 0.74);
  backdrop-filter: blur(4px);
  color: #ffffff;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 9px;
  border-radius: 999px;
  line-height: 1.4;
}

.mp-vote-pill {
  background: #3b63f6;
  color: #ffffff;
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  line-height: 1.4;
}

/* Bottom-right source badge matching Screenshot 2 */
.mp-source-corner {
  position: absolute;
  right: 7px;
  bottom: 7px;
  z-index: 2;
  width: 18px;
  height: 18px;
  border-radius: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  font-weight: 800;
  background: rgba(16, 185, 129, 0.18);
  border: 1px solid rgba(16, 185, 129, 0.75);
  color: #10b981;
  transition: opacity 0.18s ease;
}
.mp-source-corner.bangumi {
  background: rgba(236, 72, 153, 0.18);
  border-color: rgba(236, 72, 153, 0.75);
  color: #f472b6;
}
.mp-source-corner.anilist {
  background: rgba(239, 68, 68, 0.18);
  border-color: rgba(239, 68, 68, 0.75);
  color: #f87171;
}
.mp-media-card:hover .mp-source-corner {
  opacity: 0;
}

.mp-poster-overlay {
  position: absolute;
  inset: 0;
  z-index: 2;
  background: linear-gradient(
    180deg,
    rgba(10, 12, 18, 0.25) 0%,
    rgba(10, 12, 18, 0.18) 32%,
    rgba(10, 12, 18, 0.82) 70%,
    rgba(10, 12, 18, 0.95) 100%
  );
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  padding: 9px 11px;
  opacity: 0;
  transition: opacity 0.2s ease;
}

.mp-media-card:hover .mp-poster-overlay,
.mp-poster-overlay.always-show,
.mp-poster-overlay.is-subscribed {
  opacity: 1;
}

.mp-overlay-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mp-overlay-bottom {
  display: flex;
  flex-direction: column;
  color: #ffffff;
}

.mp-meta-year {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.85);
  line-height: 1.2;
}

.mp-meta-title {
  font-size: 14px;
  font-weight: 700;
  margin-top: 2px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  line-height: 1.28;
}

.mp-meta-desc,
.mp-meta-status {
  margin-top: 4px;
  font-size: 11px;
  line-height: 1.38;
  color: rgba(255, 255, 255, 0.78);
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.mp-meta-status {
  -webkit-line-clamp: 1;
  color: #93c5fd;
  font-weight: 600;
}

.mp-overlay-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
  padding-top: 2px;
}

.mp-card-act-btn {
  border: 0;
  background: transparent;
  color: rgba(255, 255, 255, 0.9);
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  padding: 0;
  transition: transform 0.15s ease, background 0.15s ease;
}

.mp-card-act-btn:hover {
  background: rgba(255, 255, 255, 0.15);
  transform: scale(1.12);
}

.mp-card-act-btn.heart-btn.active {
  color: #ef4444;
}

.mp-mini-spinner {
  width: 14px;
  height: 14px;
  border: 2px solid rgba(255, 255, 255, 0.35);
  border-top-color: #ffffff;
  border-radius: 50%;
  animation: mp-spin 0.75s linear infinite;
}

@keyframes mp-spin {
  to {
    transform: rotate(360deg);
  }
}

/* Mobile & Touch: Always display title and quick actions without requiring hover */
@media (hover: none), (max-width: 768px) {
  .mp-media-card:hover {
    transform: none;
    box-shadow: 0 3px 12px rgba(20, 20, 40, 0.12);
  }

  .mp-media-card:hover .mp-poster-img {
    transform: none;
  }

  .mp-source-corner {
    display: none;
  }

  .mp-poster-overlay {
    opacity: 1;
    padding: 8px 9px;
    background: linear-gradient(
      180deg,
      rgba(10, 12, 18, 0.02) 0%,
      rgba(10, 12, 18, 0.06) 44%,
      rgba(10, 12, 18, 0.78) 76%,
      rgba(10, 12, 18, 0.94) 100%
    );
  }

  .mp-media-card:not(.no-poster) .mp-meta-desc {
    display: none;
  }

  .mp-meta-title {
    font-size: 13px;
  }

  .mp-overlay-actions {
    margin-top: 5px;
  }

  .mp-card-act-btn {
    width: 30px;
    height: 30px;
    background: rgba(255, 255, 255, 0.16);
  }
}
</style>
