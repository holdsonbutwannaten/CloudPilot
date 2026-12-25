<template>
  <n-modal
    :show="show"
    preset="card"
    :title="title || '选择网盘目录'"
    style="width: min(600px, calc(100vw - 32px))"
    @update:show="$emit('update:show', $event)"
  >
    <div class="dir-picker">
      <div class="dir-toolbar">
        <n-button size="small" quaternary :disabled="currentPath === '/' || loading" @click="goUp">
          ↑ 上级
        </n-button>
        <div class="dir-crumbs">
          <n-breadcrumb>
            <n-breadcrumb-item
              v-for="c in crumbs"
              :key="c.path"
              @click="openPath(c.path)"
            >
              {{ c.name }}
            </n-breadcrumb-item>
          </n-breadcrumb>
        </div>
        <n-button size="small" quaternary :loading="loading" @click="openPath(currentPath)">
          刷新
        </n-button>
      </div>

      <n-alert v-if="error" type="error" :bordered="false" style="margin-bottom: 10px">
        {{ error }}
      </n-alert>

      <n-spin :show="loading">
        <div class="dir-list">
          <button
            v-for="it in folders"
            :key="it.path"
            type="button"
            class="dir-row"
            @click="openPath(it.path)"
          >
            <span class="dir-icon">📁</span>
            <span class="dir-name" :title="it.name">{{ it.name }}</span>
            <span class="dir-enter">进入 ›</span>
          </button>
          <n-empty
            v-if="!loading && !error && !folders.length"
            description="当前目录下没有子文件夹，可直接选择此目录"
            style="padding: 28px 0"
          />
        </div>
      </n-spin>

      <div class="dir-selected-bar">
        <span class="dir-selected-label">当前路径：</span>
        <code class="dir-selected-path">{{ currentPath }}</code>
      </div>
    </div>

    <template #footer>
      <div class="dir-footer">
        <n-button size="small" @click="$emit('update:show', false)">取消</n-button>
        <n-button size="small" type="primary" :disabled="loading" @click="confirm">
          选择此目录
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NAlert, NBreadcrumb, NBreadcrumbItem, NButton, NEmpty, NModal, NSpin } from 'naive-ui'
import { api } from '../api'

const props = defineProps<{
  show: boolean
  title?: string
  storageId?: string
  driver: string
  addition: Record<string, any>
  initialPath?: string
}>()

const emit = defineEmits<{
  (e: 'update:show', val: boolean): void
  (e: 'select', path: string): void
}>()

const currentPath = ref('/')
const folders = ref<Array<{ name: string; path: string }>>([])
const loading = ref(false)
const error = ref('')

const crumbs = computed(() => {
  const parts = currentPath.value.split('/').filter(Boolean)
  const out = [{ name: '网盘根目录', path: '/' }]
  let acc = ''
  for (const part of parts) {
    acc += '/' + part
    out.push({ name: part, path: acc })
  }
  return out
})

async function openPath(path: string, fallbackRoot = false) {
  const target = path && path.startsWith('/') ? path : '/'
  loading.value = true
  error.value = ''
  try {
    const res = await api.browseStorageDraft({
      id: props.storageId || undefined,
      driver: props.driver,
      addition: props.addition,
      path: target,
      dirs_only: true
    })
    currentPath.value = res.path || target
    folders.value = (res.items || []).filter(i => i.is_dir)
  } catch (e: any) {
    if (fallbackRoot && target !== '/') {
      await openPath('/', false)
      return
    }
    error.value = e?.message || '读取网盘目录失败，请先填写有效的网盘凭据'
    folders.value = []
  } finally {
    loading.value = false
  }
}

function goUp() {
  const parts = currentPath.value.split('/').filter(Boolean)
  parts.pop()
  openPath('/' + parts.join('/'))
}

function confirm() {
  emit('select', currentPath.value)
  emit('update:show', false)
}

watch(
  () => props.show,
  (visible) => {
    if (visible) {
      const start = (props.initialPath || '/').trim()
      void openPath(start.startsWith('/') ? start : '/', true)
    }
  }
)
</script>

<style scoped>
.dir-picker {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dir-toolbar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  border-radius: 10px;
  background: #f2f5fc;
}
.dir-crumbs {
  flex: 1;
  min-width: 0;
  overflow-x: auto;
}
.dir-list {
  min-height: 210px;
  max-height: 320px;
  overflow-y: auto;
  border: 1px solid #e4e9f5;
  border-radius: 10px;
  padding: 6px;
}
.dir-row {
  width: 100%;
  border: 0;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  cursor: pointer;
  text-align: left;
  color: #2e263d;
  font: inherit;
  transition: background 0.14s ease;
}
.dir-row:hover {
  background: #f4f7ff;
}
.dir-icon {
  font-size: 16px;
  flex-shrink: 0;
}
.dir-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13.5px;
  font-weight: 500;
}
.dir-enter {
  font-size: 12px;
  color: #3b63f6;
  flex-shrink: 0;
}
.dir-selected-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  border-radius: 10px;
  background: #f7f9ff;
  border: 1px solid #e4e9f5;
  font-size: 12.5px;
}
.dir-selected-label {
  color: #64748b;
  flex-shrink: 0;
}
.dir-selected-path {
  color: #1e3a9e;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.dir-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
}

@media (max-width: 640px) {
  .dir-toolbar {
    flex-wrap: wrap;
    padding: 6px 8px;
  }
  .dir-crumbs {
    order: 3;
    flex-basis: 100%;
  }
  .dir-row {
    min-height: 42px;
  }
}
</style>
