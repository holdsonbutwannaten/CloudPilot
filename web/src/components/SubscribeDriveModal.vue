<template>
  <n-modal
    :show="show"
    preset="card"
    :title="modalTitle"
    style="width: min(560px, calc(100vw - 32px))"
    @update:show="$emit('update:show', $event)"
  >
    <n-spin :show="loading">
      <div v-if="!loading && !mounts.length" class="sdm-empty">
        <n-alert type="warning" :bordered="false">
          尚未接入任何已启用的网盘，请先在「设定 → 连接」接入夸克、百度或阿里云盘。
        </n-alert>
        <n-button size="small" type="primary" style="margin-top: 12px" @click="goSettings">
          前往连接页添加网盘
        </n-button>
      </div>

      <div v-else class="sdm-body">
        <div class="sdm-hint">请选择此{{ mediaType === 'movie' ? '电影' : '剧集' }}要保存的目标网盘：</div>

        <div class="sdm-list">
          <button
            v-for="m in mounts"
            :key="m.id"
            type="button"
            class="sdm-card"
            :class="{ active: selectedId === m.id }"
            @click="selectedId = m.id"
          >
            <DriveLogo :driver="m.driver" :size="36" :fallback-text="m.icon_text" :tone="m.tone" :alt="m.driver_label" />
            <div class="sdm-copy">
              <div class="sdm-name-row">
                <strong>{{ m.name }}</strong>
                <n-tag size="tiny" :bordered="false">{{ m.driver_label }}</n-tag>
                <n-tag v-if="m.is_primary" size="tiny" type="primary" :bordered="false">主选网盘</n-tag>
              </div>
              <div class="sdm-path" :title="previewPath(m)">
                保存至：<code>{{ previewPath(m) }}</code>
              </div>
            </div>
            <span class="sdm-radio" :class="{ checked: selectedId === m.id }"></span>
          </button>
        </div>

        <div class="sdm-custom">
          <n-input
            v-model:value="customDir"
            size="small"
            clearable
            :placeholder="`自定义网盘内目录（留空自动存入 ${defaultRelDir}）`"
          />
        </div>
      </div>
    </n-spin>

    <template #footer>
      <div class="sdm-footer">
        <n-button size="small" @click="$emit('update:show', false)">取消</n-button>
        <n-button
          size="small"
          type="primary"
          :disabled="loading || !selectedId"
          @click="confirm"
        >
          确认订阅并保存
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { NAlert, NButton, NInput, NModal, NSpin, NTag } from 'naive-ui'
import { api, type StorageMount } from '../api'
import DriveLogo from './DriveLogo.vue'

const props = defineProps<{
  show: boolean
  title: string
  year?: string
  mediaType: 'movie' | 'tv'
  season?: number
}>()

const emit = defineEmits<{
  (e: 'update:show', val: boolean): void
  (e: 'confirm', payload: { storage_id: string; save_dir?: string }): void
}>()

const router = useRouter()
const loading = ref(false)
const mounts = ref<StorageMount[]>([])
const selectedId = ref('')
const customDir = ref('')

const modalTitle = computed(() => {
  const kind = props.mediaType === 'movie' ? '电影' : '剧集'
  const s = props.mediaType === 'tv' && typeof props.season === 'number' && props.season >= 0
    ? (props.season === 0 ? ' · 特别篇' : ` · 第${props.season}季`)
    : ''
  return `订阅${kind}：${props.title}${s}`
})

const selectedMount = computed(() => mounts.value.find(m => m.id === selectedId.value))

function computeRelDir(m: StorageMount | undefined) {
  const base = props.mediaType === 'movie'
    ? (m?.movie_dir || '/影视/电影')
    : (m?.tv_dir || '/影视/电视剧')
  const folder = props.year ? `${props.title} (${props.year})` : props.title
  const cleanBase = base === '/' ? '' : base.replace(/\/+$/, '')
  if (props.mediaType === 'movie') return `${cleanBase}/${folder}`
  const season = typeof props.season === 'number' && props.season >= 0 ? props.season : 1
  const seasonDir = season === 0 ? 'Specials' : `Season ${String(season).padStart(2, '0')}`
  return `${cleanBase}/${folder}/${seasonDir}`
}

const defaultRelDir = computed(() => computeRelDir(selectedMount.value))

function previewPath(m: StorageMount) {
  const rel = computeRelDir(m)
  return `${m.mount_path.replace(/\/+$/, '')}${rel}`
}

async function loadMounts() {
  loading.value = true
  try {
    const res = await api.storages()
    mounts.value = (res.items || []).filter(m => !m.disabled)
    const primary = mounts.value.find(m => m.is_primary) || mounts.value[0]
    selectedId.value = primary?.id || ''
  } catch {
    mounts.value = []
    selectedId.value = ''
  } finally {
    loading.value = false
  }
}

function goSettings() {
  emit('update:show', false)
  router.push('/settings')
}

function confirm() {
  if (!selectedId.value) return
  const dir = customDir.value.trim()
  emit('confirm', {
    storage_id: selectedId.value,
    ...(dir ? { save_dir: dir } : {})
  })
  emit('update:show', false)
}

watch(
  () => props.show,
  (visible) => {
    if (visible) {
      customDir.value = ''
      void loadMounts()
    }
  }
)
</script>

<style scoped>
.sdm-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.sdm-hint {
  font-size: 13px;
  color: #4b465c;
  font-weight: 500;
}
.sdm-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}
.sdm-card {
  width: 100%;
  border: 1.5px solid #e4e9f5;
  border-radius: 12px;
  background: #f8faff;
  padding: 11px 13px;
  display: flex;
  align-items: center;
  gap: 11px;
  cursor: pointer;
  text-align: left;
  font: inherit;
  color: inherit;
  transition: border-color 0.14s ease, background 0.14s ease;
}
.sdm-card:hover {
  border-color: #93aafd;
  background: #f4f7ff;
}
.sdm-card.active {
  border-color: #3b63f6;
  background: #ebf0ff;
}
.sdm-copy {
  flex: 1;
  min-width: 0;
}
.sdm-name-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.sdm-name-row strong {
  font-size: 14px;
  color: #2e263d;
}
.sdm-path {
  margin-top: 3px;
  font-size: 11.5px;
  color: #6f6b7d;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sdm-path code {
  color: #1e3a9e;
}
.sdm-radio {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  border: 2px solid #93aafd;
  flex-shrink: 0;
  position: relative;
}
.sdm-radio.checked {
  border-color: #3b63f6;
}
.sdm-radio.checked::after {
  content: '';
  position: absolute;
  inset: 3px;
  border-radius: 50%;
  background: #3b63f6;
}
.sdm-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

@media (max-width: 640px) {
  .sdm-card {
    padding: 10px;
  }
  .sdm-path {
    white-space: normal;
    overflow-wrap: anywhere;
  }
}
</style>
