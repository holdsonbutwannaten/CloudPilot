<template>
  <div class="sub-page">
    <!-- Mobile Type Filter Bar -->
    <div v-if="isMobile" class="sub-type-pills">
      <button
        type="button"
        class="sub-type-pill"
        :class="{ active: !filterType }"
        @click="setFilterType('')"
      >全部</button>
      <button
        type="button"
        class="sub-type-pill"
        :class="{ active: filterType === 'movie' }"
        @click="setFilterType('movie')"
      >电影</button>
      <button
        type="button"
        class="sub-type-pill"
        :class="{ active: filterType === 'tv' }"
        @click="setFilterType('tv')"
      >电视剧</button>
    </div>

    <!-- Poster Cards of Subscribed Media -->
    <div v-if="filteredPosterSubs.length" style="margin-bottom: 22px">
      <h2 class="mp-sub-heading">
        {{ filterType === 'movie' ? '电影订阅' : filterType === 'tv' ? '电视剧订阅' : '我的订阅' }}
      </h2>
      <div class="mp-poster-grid">
        <MediaCard
          v-for="s in filteredPosterSubs"
          :key="s.id"
          :item="{
            id: s.tmdb_id,
            media: s.media_type || 'tv',
            title: s.keyword,
            year: s.year,
            vote: s.vote,
            poster: s.poster,
            backdrop: s.backdrop,
            overview: s.best_title ? `已入库：${s.best_title}` : s.overview,
            season: s.season,
            transfer_status: s.transfer_status,
            transfer_error: s.transfer_error,
            subscribed: true
          }"
          @subscribed="refreshList()"
        />
      </div>
    </div>

    <n-card :bordered="false" size="small" title="新建关键词订阅">
      <div class="sub-form-grid">
        <div class="sub-field span-5">
          <n-input v-model:value="form.keyword" placeholder="关键词，如：现在就出发 第四季" />
        </div>
        <div class="sub-field span-4">
          <n-select
            v-model:value="form.storage_id"
            :options="storageOptions"
            placeholder="选择保存网盘"
            :disabled="!storageOptions.length"
          />
        </div>
        <div class="sub-field span-3">
          <n-input v-model:value="form.include_words" placeholder="包含词(逗号)" />
        </div>
        <div class="sub-field span-3">
          <n-input v-model:value="form.exclude_words" placeholder="排除词(逗号)" />
        </div>
        <div class="sub-field span-3">
          <n-input-number v-model:value="form.interval_min" :min="30" :step="30" style="width:100%"
                          :input-props="{ 'aria-label': '订阅间隔' }">
            <template #suffix>分钟</template>
          </n-input-number>
        </div>
        <div class="sub-field span-3">
          <n-input v-model:value="form.save_dir" :placeholder="saveDirPlaceholder" />
        </div>
        <div class="sub-field span-3 sub-submit-field">
          <n-button type="primary" block :loading="saving" @click="add">订阅并优选转存</n-button>
        </div>
      </div>
      <div class="hint">提交订阅后，系统会在后台按所选网盘优选资源并自动转存到对应电影/电视剧目录。</div>
    </n-card>

    <n-card :bordered="false" size="small" title="订阅列表" style="margin-top: 16px">
      <template #header-extra>
        <n-button size="tiny" quaternary @click="refreshList()">刷新</n-button>
      </template>

      <!-- Desktop Table View -->
      <div v-if="!isMobile" class="sub-table-wrap">
        <n-table :single-line="false" size="small">
          <thead>
            <tr>
              <th>订阅内容</th>
              <th>入库结果</th>
              <th>目标云盘目录</th>
              <th>状态</th>
              <th>上次运行</th>
              <th style="width:212px">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="s in filteredItems" :key="s.id">
              <td>
                <strong style="cursor:pointer;color:#2546d4" @click="openMedia(s)">{{ s.keyword }}</strong>
              </td>
              <td class="dim">
                <span v-if="s.best_title" style="color:#16a34a;font-weight:500">✓ {{ s.best_title }}</span>
                <span v-else>等待寻源</span>
              </td>
              <td class="dim">
                <div class="sub-storage-cell">
                  <n-tag v-if="s.storage_name" size="tiny" :bordered="false" type="primary">
                    <span class="sub-drive-tag">
                      <DriveLogo v-if="s.storage_driver" :driver="s.storage_driver" :size="14" :radius="3" />
                      {{ s.storage_name }}
                    </span>
                  </n-tag>
                  <span
                    class="sub-path-link"
                    :title="s.full_save_dir || s.save_dir"
                    @click="router.push({ path: '/files', query: { path: s.full_save_dir || s.save_dir } })"
                  >
                    {{ s.save_dir }}
                  </span>
                </div>
              </td>
              <td class="subscription-status" aria-live="polite">
                <n-tag size="tiny" :type="transferStatusInfo(s.transfer_status)?.type || 'info'">
                  {{ transferStageInfo(s)?.label || transferStatusInfo(s.transfer_status)?.label || '监控中' }}
                </n-tag>
                <div v-if="transferStageInfo(s)?.detail" class="transfer-detail">{{ transferStageInfo(s)?.detail }}</div>
                <div v-if="episodeCoverageText(s)" class="transfer-detail">{{ episodeCoverageText(s) }}</div>
                <div v-if="transferErrorText(s)" class="transfer-error">{{ transferErrorText(s) }}</div>
              </td>
              <td class="dim">{{ s.last_run ? new Date(s.last_run * 1000).toLocaleString() : '未运行' }}</td>
              <td>
                <n-space :size="4">
                  <n-button size="tiny" type="primary" quaternary @click="episodeSub = s">
                    分集详情
                  </n-button>
                  <n-button
                    size="tiny" type="primary" ghost
                    :loading="running.has(s.id)"
                    :disabled="!!queuedTransferStatus(s)"
                    @click="run(s)"
                  >
                    重新优选转存
                  </n-button>
                  <n-button size="tiny" quaternary type="error" @click="del(s)">删除</n-button>
                </n-space>
              </td>
            </tr>
          </tbody>
        </n-table>
      </div>

      <!-- Mobile Card List View -->
      <div v-else-if="filteredItems.length" class="sub-mobile-list">
        <article v-for="s in filteredItems" :key="s.id" class="sub-mobile-card">
          <div class="sub-mobile-top">
            <strong class="sub-mobile-title" @click="openMedia(s)">{{ s.keyword }}</strong>
            <n-tag size="tiny" :type="transferStatusInfo(s.transfer_status)?.type || 'info'">
              {{ transferStageInfo(s)?.label || transferStatusInfo(s.transfer_status)?.label || '监控中' }}
            </n-tag>
          </div>

          <div class="sub-mobile-result">
            <span v-if="s.best_title" class="sub-mobile-ok">✓ {{ s.best_title }}</span>
            <span v-else class="dim">等待寻源</span>
          </div>

          <div v-if="transferStageInfo(s)?.detail" class="transfer-detail">{{ transferStageInfo(s)?.detail }}</div>
          <div v-if="episodeCoverageText(s)" class="transfer-detail">{{ episodeCoverageText(s) }}</div>
          <div v-if="transferErrorText(s)" class="transfer-error">{{ transferErrorText(s) }}</div>

          <div class="sub-mobile-meta">
            <div class="sub-storage-cell">
              <n-tag v-if="s.storage_name" size="tiny" :bordered="false" type="primary">
                <span class="sub-drive-tag">
                  <DriveLogo v-if="s.storage_driver" :driver="s.storage_driver" :size="14" :radius="3" />
                  {{ s.storage_name }}
                </span>
              </n-tag>
              <span
                class="sub-path-link"
                @click="router.push({ path: '/files', query: { path: s.full_save_dir || s.save_dir } })"
              >
                {{ s.save_dir }}
              </span>
            </div>
            <span class="dim">{{ s.last_run ? new Date(s.last_run * 1000).toLocaleString() : '未运行' }}</span>
          </div>

          <div class="sub-mobile-actions">
            <n-button size="small" type="primary" quaternary @click="episodeSub = s">
              分集详情
            </n-button>
            <n-button
              size="small" type="primary" ghost
              :loading="running.has(s.id)"
              :disabled="!!queuedTransferStatus(s)"
              @click="run(s)"
            >
              重新优选
            </n-button>
            <n-button size="small" quaternary type="error" @click="del(s)">删除</n-button>
          </div>
        </article>
      </div>

      <n-empty v-if="!filteredItems.length" description="还没有订阅，去搜索或推荐页点红心即可一键订阅并自动转存" style="margin: 30px 0" />
    </n-card>

    <SubscriptionEpisodes
      v-if="episodeSub"
      :key="episodeSub.id"
      :subscription-id="episodeSub.id"
      :title="episodeSub.keyword"
      @close="episodeSub = null"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NCard, NInput, NInputNumber, NSelect, NButton, NSpace, NTable, NTag, NEmpty, useMessage } from 'naive-ui'
import {
  api, createTransferPoller, episodeCoverageText, isTransferActive, queuedTransferStatus,
  transferErrorText, transferStageInfo, transferStatusInfo,
  type StorageMount, type Subscription
} from '../api'
import { useViewport } from '../composables/useViewport'
import MediaCard from '../components/MediaCard.vue'
import SubscriptionEpisodes from '../components/SubscriptionEpisodes.vue'
import DriveLogo from '../components/DriveLogo.vue'

const { isMobile } = useViewport()
const route = useRoute()
const router = useRouter()
const items = ref<Subscription[]>([])
const saving = ref(false)
const running = ref(new Set<number>())
const episodeSub = ref<Subscription | null>(null)
const message = useMessage()
const mounts = ref<StorageMount[]>([])
const defaultInterval = 360
const form = reactive({
  keyword: '',
  storage_id: '' as string | null,
  include_words: '',
  exclude_words: '',
  interval_min: defaultInterval as number | null,
  save_dir: ''
})

const storageOptions = computed(() =>
  mounts.value.filter(m => !m.disabled).map(m => ({
    label: `${m.name}${m.is_primary ? '（主盘）' : ''} · ${m.driver_label}`,
    value: m.id
  }))
)

const selectedMount = computed(() => mounts.value.find(m => m.id === form.storage_id))
const saveDirPlaceholder = computed(() => {
  const m = selectedMount.value
  if (!m) return '转存目录（留空自动）'
  const base = filterType.value === 'movie' ? m.movie_dir : m.tv_dir
  return `留空自动存入 ${base}`
})

async function loadStorages() {
  try {
    const res = await api.storages()
    mounts.value = (res.items || []).filter(m => !m.disabled)
    if (!form.storage_id || !mounts.value.some(m => m.id === form.storage_id)) {
      const primary = mounts.value.find(m => m.is_primary) || mounts.value[0]
      form.storage_id = primary?.id || null
    }
  } catch { /* ignore */ }
}

const polling = createTransferPoller(() => { void load(true) }, { watchIdle: true })
let listRequest: AbortController | undefined
let disposed = false

const filterType = computed(() => (route.query.type as string) || '')

function setFilterType(type: string) {
  router.replace({ path: '/subscribe', query: type ? { type } : {} })
}

const filteredItems = computed(() => {
  if (!filterType.value) return items.value
  return items.value.filter((i) => (i.media_type || 'tv') === filterType.value)
})

const filteredPosterSubs = computed(() =>
  filteredItems.value.filter((i) => i.tmdb_id && i.poster)
)

async function load(quiet = false) {
  if (disposed) return
  polling.pause()
  listRequest?.abort()
  const request = new AbortController()
  listRequest = request
  try {
    const result = await api.subs(request.signal)
    if (!request.signal.aborted) items.value = result.items || []
  } catch (e: any) {
    if (!request.signal.aborted && !quiet) message.error(e.message)
  } finally {
    if (!request.signal.aborted) {
      listRequest = undefined
      polling.schedule(items.value.some(isTransferActive))
    }
  }
}

function refreshList() {
  polling.reset()
  return load()
}

function openMedia(s: Subscription) {
  if (s.tmdb_id) {
    router.push({
      path: '/media',
      query: {
        media_source: 'themoviedb',
        media_id: String(s.tmdb_id),
        title: s.keyword,
        type: s.media_type === 'movie' ? '电影' : '电视剧'
      }
    })
  } else {
    router.push({ path: '/discover', query: { kw: s.keyword } })
  }
}

async function add() {
  const keyword = form.keyword.trim()
  if (!keyword || saving.value) return
  saving.value = true
  try {
    const res = await api.mediaSubscribe({
      title: keyword,
      media_type: filterType.value || 'tv',
      season: -1,
      include_words: form.include_words.trim(),
      exclude_words: form.exclude_words.trim(),
      interval_min: form.interval_min ?? defaultInterval,
      save_dir: form.save_dir.trim(),
      ...(form.storage_id ? { storage_id: form.storage_id } : {})
    })
    form.keyword = ''
    const queuedStatus = queuedTransferStatus(res)
    if (queuedStatus) {
      message.info(transferStatusInfo(queuedStatus).label)
    } else if (res.transferred && res.best) {
      message.success(`已优选「${res.best.title}」并自动转存至云盘 ${res.best.save_dir}`)
    } else {
      message.info('已添加订阅')
    }
    await refreshList()
  } catch (e: any) {
    message.error(e.message)
  } finally {
    saving.value = false
  }
}

async function del(s: Subscription) {
  try {
    await api.delSub(s.id)
    message.success('已删除')
    await load()
  } catch (e: any) {
    message.error(e.message)
  }
}

async function run(s: Subscription) {
  if (running.value.has(s.id) || queuedTransferStatus(s)) return
  running.value.add(s.id)
  try {
    const r = await api.runSub(s.id)
    const queuedStatus = queuedTransferStatus(r)
    if (queuedStatus) {
      const row = items.value.find(item => item.id === s.id)
      if (row) {
        row.transfer_status = queuedStatus
        row.transfer_error = r.transfer_error
      }
      message.info(transferStatusInfo(queuedStatus).label)
    } else if (r.saved > 0) {
      message.success(`优选转存成功：${r.best_title || s.keyword}`)
    } else {
      message.info(`搜索到 ${r.found} 条结果，暂无新链接需要转存`)
    }
    await refreshList()
  } catch (e: any) {
    message.error(e.message)
  } finally {
    running.value.delete(s.id)
  }
}

onMounted(() => { void load(); void loadStorages() })
onBeforeUnmount(() => {
  disposed = true
  polling.reset()
  listRequest?.abort()
})
</script>

<style scoped>
.sub-type-pills {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
}
.sub-type-pill {
  border: 0;
  background: #ffffff;
  color: #475569;
  font-size: 13px;
  font-weight: 500;
  padding: 6px 14px;
  border-radius: 999px;
  cursor: pointer;
  box-shadow: 0 1px 6px rgba(34, 41, 47, 0.05);
}
.sub-type-pill.active {
  background: #3b63f6;
  color: #ffffff;
  font-weight: 600;
}
.mp-sub-heading {
  margin: 0 0 14px;
  font-size: 19px;
  font-weight: 700;
  color: #2546d4;
}
.mp-poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 186px));
  gap: 18px;
}
.sub-form-grid {
  display: grid;
  grid-template-columns: repeat(24, minmax(0, 1fr));
  gap: 10px;
}
.sub-field {
  min-width: 0;
}
.span-5 { grid-column: span 5; }
.span-4 { grid-column: span 4; }
.span-3 { grid-column: span 3; }

.sub-table-wrap {
  overflow-x: auto;
}
.sub-mobile-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.sub-mobile-card {
  border: 1px solid #e4e9f5;
  border-radius: 12px;
  background: #f8faff;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sub-mobile-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.sub-mobile-title {
  color: #2546d4;
  font-size: 14.5px;
  line-height: 1.35;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.sub-mobile-result {
  font-size: 12.5px;
  line-height: 1.4;
  overflow-wrap: anywhere;
}
.sub-mobile-ok {
  color: #16a34a;
  font-weight: 500;
}
.sub-mobile-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-top: 2px;
}
.sub-mobile-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
  padding-top: 8px;
  border-top: 1px solid #e8edf7;
}
.hint {
  margin-top: 10px;
  color: #8a8d93;
  font-size: 12px;
}
.dim {
  color: #8a8d93;
  font-size: 12px;
}
.sub-storage-cell {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.sub-drive-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.sub-path-link {
  cursor: pointer;
  color: #2546d4;
  overflow-wrap: anywhere;
}
.sub-path-link:hover {
  text-decoration: underline;
}
.subscription-status {
  min-width: 128px;
}
.transfer-detail {
  margin-top: 3px;
  color: #666275;
  font-size: 12px;
}
.transfer-error {
  color: #b45309;
  font-size: 12px;
  margin-top: 3px;
  overflow-wrap: anywhere;
}

@media (max-width: 960px) {
  .sub-form-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .span-5, .span-4, .span-3 {
    grid-column: span 1;
  }
  .sub-submit-field {
    grid-column: 1 / -1;
  }
}

@media (max-width: 768px) {
  .mp-sub-heading {
    font-size: 17px;
    margin-bottom: 10px;
  }
  .mp-poster-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
}

@media (max-width: 640px) {
  .sub-form-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 480px) {
  .mp-poster-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
}
</style>
