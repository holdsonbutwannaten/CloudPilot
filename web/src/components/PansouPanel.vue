<template>
  <div class="mp-pansou-panel">
    <div class="mp-pansou-bar">
      <div class="mp-pansou-inputs">
        <n-input
          v-model:value="localKw"
          placeholder="输入片名、综艺或资源关键词搜索网盘分享链接..."
          clearable
          class="mp-pansou-input"
          @keyup.enter="triggerSearch"
        />
        <n-select
          v-model:value="types"
          multiple
          :options="typeOptions"
          class="mp-pansou-select"
          placeholder="网盘类型"
        />
        <n-button type="primary" :loading="loading" @click="triggerSearch">搜索网盘源</n-button>
      </div>
      <span v-if="searched" class="mp-pansou-hint">
        共 {{ total }} 条 · 原始命中 {{ rawTotal }}
      </span>
    </div>

    <n-spin :show="loading">
      <div v-if="items.length" class="mp-pansou-grid">
        <div v-for="(it, i) in items" :key="it.url || i" class="mp-pansou-card">
          <div class="mp-pansou-main">
            <div class="mp-pansou-title" :title="it.title || it.note || it.url">
              {{ it.title || it.note || it.url }}
            </div>
            <div class="mp-pansou-meta">
              <n-tag size="tiny" :type="driveTagType(it.type)">
                <span class="mp-pansou-drive-tag">
                  <DriveLogo
                    v-if="['quark', 'baidu', 'aliyun'].includes(it.type)"
                    :driver="it.type"
                    :size="14"
                    :radius="3"
                  />
                  {{ driveLabel(it.type) }}
                </span>
              </n-tag>
              <n-tag v-if="it.password" size="tiny" type="warning">提取码 {{ it.password }}</n-tag>
              <span v-if="it.source" class="mp-pansou-src">{{ it.source }}</span>
              <span v-if="it.datetime" class="mp-pansou-dim">{{ (it.datetime || '').slice(0, 10) }}</span>
            </div>
            <div class="mp-pansou-url" :title="it.url">{{ it.url }}</div>
          </div>
          <div class="mp-pansou-act">
            <n-button
              v-if="canDirectSave(it.type)"
              size="small"
              type="primary"
              :loading="saving === i"
              :disabled="it.saved"
              @click="save(it, i)"
            >
              {{ it.saved ? '已转存' : `转存到${driveLabel(it.type)}` }}
            </n-button>
            <n-button v-else size="small" quaternary @click="copy(it.url)">复制</n-button>
          </div>
        </div>
      </div>

      <n-empty
        v-else-if="searched && !loading"
        description="没有找到匹配的网盘资源，换个关键词试试"
        style="margin: 56px 0"
      />
      <n-empty
        v-else-if="!loading"
        description="输入片名或关键词，检索 PanSou 夸克 / 百度 / 阿里云盘分享链接并一键转存"
        style="margin: 56px 0"
      />
    </n-spin>
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { NInput, NSelect, NButton, NTag, NSpin, NEmpty, useMessage } from 'naive-ui'
import { api, type StorageMount } from '../api'
import DriveLogo from './DriveLogo.vue'

const props = withDefaults(defineProps<{
  keyword?: string
  autoSearch?: boolean
}>(), {
  keyword: '',
  autoSearch: true
})

const emit = defineEmits<{
  (e: 'search', kw: string): void
}>()

const message = useMessage()
const localKw = ref(props.keyword || '')
const types = ref<string[]>(['quark', 'baidu', 'aliyun'])
const mounts = ref<StorageMount[]>([])
const loading = ref(false)
const searched = ref(false)
const items = ref<any[]>([])
const total = ref(0)
const rawTotal = ref(0)
const saving = ref(-1)
let searchSeq = 0
let lastSearchedKw = ''

const typeOptions = [
  { label: '夸克', value: 'quark' },
  { label: '百度', value: 'baidu' },
  { label: '阿里', value: 'aliyun' },
  { label: '115', value: '115' },
  { label: '迅雷', value: 'xunlei' },
  { label: '123', value: '123' }
]

const driveLabels: Record<string, string> = {
  quark: '夸克',
  baidu: '百度',
  aliyun: '阿里',
  '115': '115',
  xunlei: '迅雷',
  '123': '123'
}

function driveLabel(typ: string) {
  return driveLabels[typ] || typ
}

function driveTagType(typ: string) {
  if (typ === 'quark') return 'success'
  if (typ === 'baidu') return 'info'
  if (typ === 'aliyun') return 'warning'
  return 'default'
}

function targetMountFor(typ: string) {
  const enabled = mounts.value.filter(m => !m.disabled && m.driver === typ)
  return enabled.find(m => m.is_primary) || enabled[0]
}

function canDirectSave(typ: string) {
  if (!['quark', 'baidu', 'aliyun'].includes(typ)) return false
  if (!mounts.value.length) return typ === 'quark'
  return Boolean(targetMountFor(typ))
}

async function runSearch(query: string) {
  const q = query.trim()
  if (!q) return
  const seq = ++searchSeq
  loading.value = true
  lastSearchedKw = q
  try {
    const d = await api.search(q, types.value.length ? types.value : ['quark', 'baidu', 'aliyun'])
    if (seq !== searchSeq) return
    items.value = d.items || []
    total.value = d.total || 0
    rawTotal.value = d.raw_total || 0
    searched.value = true
  } catch (e: any) {
    if (seq === searchSeq) message.error(e.message)
  } finally {
    if (seq === searchSeq) loading.value = false
  }
}

function triggerSearch() {
  const q = localKw.value.trim()
  if (!q) return
  emit('search', q)
  runSearch(q)
}

async function save(it: any, i: number) {
  saving.value = i
  try {
    const mount = targetMountFor(it.type)
    const r = await api.transfer(
      it.url,
      it.password || '',
      it.title || it.note || '',
      '/影视/_待整理',
      mount?.id || ''
    )
    if (r.ok) {
      message.success(`已转存到${mount?.name || driveLabel(it.type)}`)
      it.saved = true
    } else {
      message.warning('转存失败，详见转存历史')
    }
  } catch (e: any) {
    message.error(e.message)
  } finally {
    saving.value = -1
  }
}

function copy(t: string) {
  navigator.clipboard.writeText(t)
  message.success('已复制链接')
}

watch(
  () => props.keyword,
  (nextKw) => {
    const q = (nextKw || '').trim()
    localKw.value = q
    if (props.autoSearch && q && q !== lastSearchedKw) {
      runSearch(q)
    }
  }
)

onMounted(async () => {
  try {
    const res = await api.storages()
    mounts.value = res.items || []
  } catch { /* ignore */ }
  const q = (props.keyword || '').trim()
  if (props.autoSearch && q) {
    runSearch(q)
  }
})
</script>

<style scoped>
.mp-pansou-panel {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.mp-pansou-bar {
  background: #ffffff;
  padding: 14px 18px;
  border-radius: 14px;
  box-shadow: 0 2px 12px rgba(34, 41, 47, 0.04);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.mp-pansou-inputs {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  flex: 1;
  min-width: 0;
}

.mp-pansou-input {
  width: 360px;
  max-width: 100%;
}

.mp-pansou-select {
  width: 180px;
}

.mp-pansou-hint {
  color: #8a8d93;
  font-size: 12px;
  white-space: nowrap;
}

.mp-pansou-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.mp-pansou-card {
  background: #ffffff;
  border-radius: 14px;
  box-shadow: 0 2px 12px rgba(34, 41, 47, 0.04);
  padding: 14px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.mp-pansou-main {
  min-width: 0;
  flex: 1;
}

.mp-pansou-title {
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 6px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #2e263d;
}

.mp-pansou-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
  font-size: 12px;
  color: #8a8d93;
}

.mp-pansou-drive-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.mp-pansou-src {
  color: #6f6b7d;
}

.mp-pansou-dim {
  color: #8a8d93;
}

.mp-pansou-url {
  margin-top: 6px;
  color: #a0a3ab;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mp-pansou-act {
  display: flex;
  align-items: center;
  flex-shrink: 0;
}

@media (max-width: 960px) {
  .mp-pansou-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .mp-pansou-bar {
    padding: 12px;
    gap: 10px;
  }

  .mp-pansou-inputs {
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 8px;
    width: 100%;
  }

  .mp-pansou-input {
    grid-column: 1 / -1;
    width: 100%;
  }

  .mp-pansou-select {
    width: 100%;
    min-width: 0;
  }

  .mp-pansou-grid {
    gap: 10px;
  }

  .mp-pansou-card {
    flex-direction: column;
    align-items: stretch;
    padding: 12px 14px;
    gap: 10px;
  }

  .mp-pansou-title {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    line-height: 1.4;
  }

  .mp-pansou-act {
    justify-content: flex-end;
  }
}
</style>
