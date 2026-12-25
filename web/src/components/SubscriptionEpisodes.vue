<template>
  <n-modal
    :show="true"
    preset="card"
    :title="`${title} · 分集详情`"
    style="width: min(880px, calc(100vw - 32px))"
    @update:show="show => { if (!show) emit('close') }"
  >
    <template #header-extra>
      <n-button size="small" :loading="loading" :disabled="marking !== null" @click="refresh">
        刷新
      </n-button>
    </template>

    <n-space vertical :size="12">
      <n-space v-if="status" align="center" :size="8">
        <n-tag size="small" :type="status.type">{{ stage?.label || status.label }}</n-tag>
        <span v-if="stage?.detail" class="episode-date">{{ stage.detail }}</span>
        <span v-if="coverage" class="episode-date">{{ coverage }}</span>
      </n-space>
      <n-alert v-if="transferError" type="warning" :bordered="false">
        {{ transferError }}
      </n-alert>
      <n-alert v-if="loadError" type="error" :bordered="false">{{ loadError }}</n-alert>

      <n-spin :show="loading">
        <div v-if="episodes.length && !isMobile" class="episode-scroll">
          <n-table :single-line="false" size="small">
            <thead>
              <tr>
                <th>分集</th>
                <th>状态</th>
                <th>云盘文件</th>
                <th>分辨率</th>
                <th>水印</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="episode in episodes" :key="episodeKey(episode)">
                <td>
                  <strong>{{ episodeLabel(episode) }}</strong>
                  <div v-if="episode.title">{{ episode.title }}</div>
                  <div v-if="episode.air_date" class="episode-date">{{ episode.air_date }}</div>
                </td>
                <td>
                  <n-space vertical align="start" :size="4">
                    <n-tag size="tiny" :type="stateInfo[episode.state].type">
                      {{ stateInfo[episode.state].label }}
                    </n-tag>
                    <n-tag v-if="episode.replacing" size="tiny" type="info">正在替换</n-tag>
                    <n-tag v-else-if="episode.state === 'saved' && episode.watermark === 'watermarked'"
                           size="tiny" type="warning">
                      待升级
                    </n-tag>
                    <n-tag v-else-if="episode.state === 'saved' && (!episode.resolution || episode.resolution < 2160)"
                           size="tiny" type="info">
                      待升 4K
                    </n-tag>
                  </n-space>
                </td>
                <td class="episode-file">{{ episode.file_name || '—' }}</td>
                <td>{{ episode.resolution ? (episode.resolution >= 2160 ? '4K (2160p)' : `${episode.resolution}p`) : '—' }}</td>
                <td class="episode-watermark">
                  <n-select
                    v-if="episode.state === 'saved' && episode.file_id"
                    :aria-label="`${episodeLabel(episode)}水印`"
                    :value="episode.watermark"
                    :options="watermarkOptions"
                    :loading="marking === episodeKey(episode)"
                    :disabled="loading || marking !== null"
                    size="small"
                    @update:value="value => markWatermark(episode, value)"
                  />
                  <span v-else>{{ episode.file_name ? watermarkLabels[episode.watermark] : '—' }}</span>
                </td>
              </tr>
            </tbody>
          </n-table>
        </div>

        <div v-else-if="episodes.length" class="episode-mobile-scroll">
          <div v-for="episode in episodes" :key="episodeKey(episode)" class="episode-mobile-card">
            <div class="episode-mobile-top">
              <div class="episode-mobile-head">
                <strong>{{ episodeLabel(episode) }}</strong>
                <span v-if="episode.air_date" class="episode-date">{{ episode.air_date }}</span>
              </div>
              <div class="episode-mobile-tags">
                <n-tag size="tiny" :type="stateInfo[episode.state].type">
                  {{ stateInfo[episode.state].label }}
                </n-tag>
                <n-tag v-if="episode.replacing" size="tiny" type="info">正在替换</n-tag>
                <n-tag v-else-if="episode.state === 'saved' && episode.watermark === 'watermarked'"
                       size="tiny" type="warning">待升级</n-tag>
                <n-tag v-else-if="episode.state === 'saved' && (!episode.resolution || episode.resolution < 2160)"
                       size="tiny" type="info">待升 4K</n-tag>
              </div>
            </div>
            <div v-if="episode.title" class="episode-mobile-title">{{ episode.title }}</div>
            <div v-if="episode.file_name" class="episode-file episode-mobile-file">{{ episode.file_name }}</div>
            <div class="episode-mobile-foot">
              <span class="episode-date">
                分辨率：{{ episode.resolution ? (episode.resolution >= 2160 ? '4K (2160p)' : `${episode.resolution}p`) : '—' }}
              </span>
              <div class="episode-mobile-watermark">
                <n-select
                  v-if="episode.state === 'saved' && episode.file_id"
                  :aria-label="`${episodeLabel(episode)}水印`"
                  :value="episode.watermark"
                  :options="watermarkOptions"
                  :loading="marking === episodeKey(episode)"
                  :disabled="loading || marking !== null"
                  size="small"
                  @update:value="value => markWatermark(episode, value)"
                />
                <span v-else class="episode-date">{{ episode.file_name ? watermarkLabels[episode.watermark] : '—' }}</span>
              </div>
            </div>
          </div>
        </div>
        <n-empty v-else-if="!loading && !loadError" description="暂无分集记录" style="margin: 24px 0" />
      </n-spin>
    </n-space>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { NAlert, NButton, NEmpty, NModal, NSelect, NSpace, NSpin, NTable, NTag, useMessage } from 'naive-ui'
import {
  api, createTransferPoller, episodeCoverageText, isTransferActive, transferErrorText, transferStageInfo, transferStatusInfo,
  type SubscriptionEpisode, type SubscriptionEpisodes, type Watermark
} from '../api'
import { useViewport } from '../composables/useViewport'

const { isMobile } = useViewport()
const props = defineProps<{ subscriptionId: number; title: string }>()
const emit = defineEmits<{ (event: 'close'): void }>()

const message = useMessage()
const result = ref<SubscriptionEpisodes>({ items: [] })
const loading = ref(false)
const loadError = ref('')
const marking = ref<string | null>(null)
const polling = createTransferPoller(() => { void load(true) })
let request: AbortController | undefined
let closed = false

const status = computed(() => transferStatusInfo(result.value.transfer_status))
const stage = computed(() => transferStageInfo(result.value))
const coverage = computed(() => episodeCoverageText(result.value))
const transferError = computed(() => transferErrorText(result.value))
const episodes = computed(() => [...result.value.items]
  .sort((a, b) => a.season - b.season || a.episode_number - b.episode_number))

const stateInfo = {
  missing: { label: '缺失', type: 'default' },
  pending: { label: '待转存', type: 'warning' },
  saved: { label: '已入库', type: 'success' }
} as const
const watermarkLabels: Record<Watermark, string> = { unknown: '水印未知', clean: '无水印', watermarked: '有水印' }
const watermarkOptions = [
  { value: 'unknown', label: watermarkLabels.unknown, disabled: true },
  { value: 'clean', label: watermarkLabels.clean },
  { value: 'watermarked', label: watermarkLabels.watermarked }
]

function episodeKey(episode: SubscriptionEpisode) {
  return `${episode.season}/${episode.episode_number}`
}

function episodeLabel(episode: SubscriptionEpisode) {
  if (episode.season >= 0) return `第 ${episode.season} 季第 ${episode.episode_number} 集`
  return episode.episode_number > 1 ? `第 ${episode.episode_number} 集` : '正片'
}

async function load(quiet = false) {
  if (closed || loading.value) return
  polling.pause()
  request?.abort()
  const controller = new AbortController()
  request = controller
  const { signal } = controller
  if (!quiet) {
    loading.value = true
    loadError.value = ''
  }
  try {
    const response = await api.subEpisodes(props.subscriptionId, signal, !quiet)
    if (!signal.aborted) {
      result.value = response
      loadError.value = ''
    }
  } catch (e: any) {
    if (!signal.aborted && !quiet) loadError.value = e.message
  } finally {
    if (!signal.aborted) {
      request = undefined
      loading.value = false
      if (marking.value === null) polling.schedule(isTransferActive(result.value))
    }
  }
}

function refresh() {
  polling.reset()
  void load()
}

async function markWatermark(episode: SubscriptionEpisode, watermark: string) {
  if (closed || loading.value || marking.value || episode.state !== 'saved' || !episode.file_id) return
  if ((watermark !== 'clean' && watermark !== 'watermarked') || watermark === episode.watermark) return
  polling.pause()
  request?.abort()
  request = undefined
  const key = episodeKey(episode)
  marking.value = key
  try {
    const updated = await api.markEpisodeWatermark(props.subscriptionId, episode.season, episode.episode_number, {
      file_id: episode.file_id,
      watermark
    })
    if (closed) return
    result.value.items = result.value.items.map(row => episodeKey(row) === key ? updated : row)
    message.success('水印标记已更新')
  } catch (e: any) {
    if (closed) return
    message.error(e.message)
    await load()
  } finally {
    marking.value = null
    if (!closed) polling.schedule(isTransferActive(result.value))
  }
}

onMounted(() => { void load() })
onBeforeUnmount(() => {
  closed = true
  polling.reset()
  request?.abort()
})
</script>

<style scoped>
.episode-scroll {
  max-height: 60vh;
  overflow: auto;
}
.episode-scroll th {
  position: sticky;
  top: 0;
  z-index: 1;
  white-space: nowrap;
}
.episode-date {
  font-size: 12px;
  color: #8a8d93;
}
.episode-file {
  overflow-wrap: anywhere;
}
.episode-watermark {
  min-width: 122px;
}

.episode-mobile-scroll {
  max-height: 60vh;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.episode-mobile-card {
  border: 1px solid #e4e9f5;
  border-radius: 10px;
  background: #f8faff;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.episode-mobile-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.episode-mobile-head {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.episode-mobile-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 4px;
}
.episode-mobile-title {
  font-size: 13px;
  color: #334155;
}
.episode-mobile-file {
  font-size: 12px;
  color: #15803d;
}
.episode-mobile-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid #e8edf7;
}
.episode-mobile-watermark {
  width: 124px;
  flex-shrink: 0;
  text-align: right;
}
</style>
