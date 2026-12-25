<template>
  <n-card :bordered="false" size="small" class="files-card">
    <template #header>
      <div class="files-header-left">
        <n-button size="small" quaternary @click="up">↑ 上级</n-button>
        <div class="files-crumbs-scroll">
          <n-breadcrumb>
            <n-breadcrumb-item v-for="(c, i) in crumbs" :key="c.path"
                               @click="open(c.path)">{{ c.name }}</n-breadcrumb-item>
          </n-breadcrumb>
        </div>
      </div>
    </template>
    <template #header-extra>
      <div class="files-toolbar">
        <template v-if="path !== '/'">
          <n-input v-model:value="newName" size="small" placeholder="新建文件夹名" class="files-mkdir-input" />
          <n-button size="small" @click="mkdir">新建</n-button>
        </template>
        <n-button v-else size="small" type="primary" ghost @click="router.push('/settings')">+ 管理网盘挂载</n-button>
        <n-button size="small" @click="load">刷新</n-button>
        <n-button v-if="organizeRun?.status === 'completed' && organizeRun.path === path"
                  size="small" @click="showOrganization = true">本次整理记录</n-button>
        <n-button size="small" type="primary" ghost
                  :disabled="loading || path === '/'" @click="scanOrganization">
          {{ organizeBusy ? '查看整理进度' : backgroundPreview && organizeRun?.path === path ? '查看整理结果' : 'AI 整理' }}
        </n-button>
      </div>
    </template>

    <n-spin :show="loading">
      <!-- Desktop Table View -->
      <div v-if="!isMobile" class="files-table-wrap">
        <n-table :single-line="false" size="small">
          <thead>
            <tr>
              <th style="width: 46%">名称</th>
              <th>{{ path === '/' ? '网盘信息' : '大小' }}</th>
              <th>{{ path === '/' ? '快捷目录' : '修改时间' }}</th>
              <th style="width: 200px">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in items" :key="f.path">
              <td>
                <span class="name" :class="{ dir: f.is_dir }" @click="f.is_dir && open(f.path)">
                  <template v-if="f.is_mount">
                    <DriveLogo :driver="f.driver" :size="24" :fallback-text="f.icon_text || '盘'" :tone="f.tone || 'violet'" :alt="f.driver_label || f.storage_name" />
                    {{ f.storage_name || f.name }}
                    <span class="dim" style="margin-left: 4px">{{ f.path }}</span>
                  </template>
                  <template v-else>
                    {{ f.is_dir ? '📁' : '🎬' }} {{ f.name }}
                  </template>
                </span>
              </td>
              <td>
                <n-space v-if="f.is_mount" :size="6" align="center">
                  <n-tag size="tiny" :bordered="false">{{ f.driver_label || f.driver }}</n-tag>
                  <n-tag v-if="f.is_primary" size="tiny" type="primary" :bordered="false">主盘</n-tag>
                </n-space>
                <template v-else>{{ f.is_dir ? '—' : fmtSize(f.size) }}</template>
              </td>
              <td class="dim">
                <n-space v-if="f.is_mount" :size="6">
                  <n-button
                    v-if="f.movie_dir"
                    size="tiny"
                    secondary
                    @click="open(joinMountSub(f.path, f.movie_dir))"
                  >
                    🎬 电影
                  </n-button>
                  <n-button
                    v-if="f.tv_dir"
                    size="tiny"
                    secondary
                    @click="open(joinMountSub(f.path, f.tv_dir))"
                  >
                    📺 电视剧
                  </n-button>
                </n-space>
                <template v-else>{{ (f.modified || '').slice(0, 19).replace('T', ' ') }}</template>
              </td>
              <td>
                <n-space v-if="f.is_mount" :size="4">
                  <n-button size="tiny" quaternary type="primary" @click="open(f.path)">打开</n-button>
                  <n-button size="tiny" quaternary @click="router.push('/settings')">管理</n-button>
                </n-space>
                <n-space v-else :size="4">
                  <n-button size="tiny" quaternary @click="rename(f)">改名</n-button>
                  <n-button size="tiny" quaternary type="error" @click="remove(f)">删除</n-button>
                </n-space>
              </td>
            </tr>
          </tbody>
        </n-table>
      </div>

      <!-- Mobile Card List View -->
      <div v-else-if="items.length" class="files-mobile-list">
        <div
          v-for="f in items"
          :key="f.path"
          class="files-mobile-item"
          :class="{ 'is-mount': f.is_mount }"
        >
          <template v-if="f.is_mount">
            <div class="files-mobile-mount-top" @click="open(f.path)">
              <DriveLogo :driver="f.driver" :size="36" :fallback-text="f.icon_text || '盘'" :tone="f.tone || 'violet'" :alt="f.driver_label || f.storage_name" />
              <div class="files-mobile-info">
                <div class="files-mobile-name-row">
                  <strong class="files-mobile-title">{{ f.storage_name || f.name }}</strong>
                  <n-tag size="tiny" :bordered="false">{{ f.driver_label || f.driver }}</n-tag>
                  <n-tag v-if="f.is_primary" size="tiny" type="primary" :bordered="false">主盘</n-tag>
                </div>
                <div class="dim">{{ f.path }}</div>
              </div>
            </div>
            <div class="files-mobile-mount-acts">
              <div class="files-mobile-shortcuts">
                <n-button
                  v-if="f.movie_dir"
                  size="small"
                  secondary
                  @click="open(joinMountSub(f.path, f.movie_dir))"
                >🎬 电影</n-button>
                <n-button
                  v-if="f.tv_dir"
                  size="small"
                  secondary
                  @click="open(joinMountSub(f.path, f.tv_dir))"
                >📺 电视剧</n-button>
              </div>
              <div class="files-mobile-btns">
                <n-button size="small" quaternary type="primary" @click="open(f.path)">打开</n-button>
                <n-button size="small" quaternary @click="router.push('/settings')">管理</n-button>
              </div>
            </div>
          </template>

          <template v-else>
            <div class="files-mobile-row-main" :class="{ clickable: f.is_dir }" @click="f.is_dir && open(f.path)">
              <span class="files-mobile-icon">{{ f.is_dir ? '📁' : '🎬' }}</span>
              <div class="files-mobile-info">
                <div class="files-mobile-name" :class="{ dir: f.is_dir }">{{ f.name }}</div>
                <div class="files-mobile-sub dim">
                  <span v-if="!f.is_dir">{{ fmtSize(f.size) }}</span>
                  <span v-if="!f.is_dir && f.modified"> · </span>
                  <span v-if="f.modified">{{ (f.modified || '').slice(0, 16).replace('T', ' ') }}</span>
                </div>
              </div>
            </div>
            <div class="files-mobile-row-acts">
              <n-button size="small" quaternary @click="rename(f)">改名</n-button>
              <n-button size="small" quaternary type="error" @click="remove(f)">删除</n-button>
            </div>
          </template>
        </div>
      </div>

      <n-empty
        v-if="!loading && !items.length"
        :description="path === '/' ? '尚未挂载任何网盘，请前往「设定 → 连接」接入网盘' : '空目录'"
        style="margin: 30px 0"
      >
        <template v-if="path === '/'" #extra>
          <n-button size="small" type="primary" @click="router.push('/settings')">前往接入网盘</n-button>
        </template>
      </n-empty>
    </n-spin>
  </n-card>

  <n-modal v-model:show="showOrganization" preset="card" class="organize-modal"
           :title="organizeRun?.status === 'completed' ? '本次整理记录' : 'AI 整理预览'"
           @update:show="onModalVisibility">
    <template v-if="organizeRun">
      <n-space align="center" :size="8" class="organize-scope">
        <n-tag v-if="organizeRun.backend === 'quark'" size="small" type="info" :bordered="false">夸克直连</n-tag>
        <span>{{ organizeRun.path }}</span>
      </n-space>
      <n-alert v-if="organizeRun.error" :type="organizeRun.status === 'failed' ? 'error' : 'warning'"
               class="organize-message">
        {{ organizeRun.error }}
        <div v-if="organizeRun.status === 'failed' && organizeRun.progress.pending > organizeRun.progress.processed">
          还有 {{ organizeRun.progress.pending - organizeRun.progress.processed }} 个视频未处理。
        </div>
      </n-alert>
      <n-alert v-if="organizeRun.unreadable_directories?.length" type="warning" class="organize-message">
        <details>
          <summary>有 {{ organizeRun.unreadable_directories.length }} 个子目录读取失败，其中的文件未纳入本次整理。</summary>
          <div v-for="directory in organizeRun.unreadable_directories" :key="directory" class="organize-path">{{ directory }}</div>
        </details>
      </n-alert>
      <div v-if="organizeRun.status === 'scanning'" class="organize-wait" role="status">
        <n-spin size="small" />
        <div>
          <strong>{{ scanStage }}</strong>
          <div class="dim">
            已扫描 {{ organizeRun.progress.directories }} 个目录，发现 {{ organizeRun.progress.videos }} 个视频
            <template v-if="organizeRun.progress.read_retries"> · 目录读取已重试 {{ organizeRun.progress.read_retries }} 次</template>
            <template v-if="['catalog', 'identifying'].includes(organizeRun.progress.stage)">
              · 已处理 {{ organizeRun.progress.processed }} / {{ organizeRun.progress.pending }} 个待识别视频
            </template>
            <template v-if="organizeRun.progress.stage === 'identifying'">
              · AI 待识别样本共 {{ organizeRun.progress.ai_inputs }} 个
            </template>
          </div>
        </div>
      </div>
      <p v-else-if="organizeRun.status === 'cancelled'" class="organize-message" role="status">扫描已取消</p>
      <template v-else-if="organizeRun.status === 'ready'">
        <template v-if="actionablePlan.length || unrecognizedList.length">
          <n-input
            v-if="isMobile"
            v-model:value="previewFilter"
            size="small"
            clearable
            placeholder="筛选文件名、路径或原因"
            style="margin-bottom: 8px"
          />
          <n-tabs v-model:value="previewTab" type="line" size="small" class="organize-tabs">
            <template v-if="!isMobile" #suffix>
              <n-input v-model:value="previewFilter" size="small" clearable
                       placeholder="筛选文件名、路径或原因" class="organize-filter" />
            </template>
            <n-tab-pane name="changes" :tab="`需要改动 (${actionablePlan.length})`">
              <div class="organize-table" v-if="filteredActionablePlan.length">
                <n-table size="small" :single-line="false">
                  <thead>
                    <tr><th>原文件名和路径</th><th>整理后文件名和路径</th><th class="organize-state">状态</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="file in filteredActionablePlan.slice(pageStart, pageStart + pageSize)" :key="file.original_path">
                      <td><strong>{{ file.original_name }}</strong><div class="dim">{{ file.original_path }}</div></td>
                      <td>
                        <strong>{{ file.new_name }}</strong>
                        <div class="dim">{{ file.new_path }}</div>
                        <div v-if="file.action === 'conflict' && file.reason" class="conflict-reason">{{ file.reason }}</div>
                      </td>
                      <td>
                        <n-tag v-if="file.action === 'conflict'" size="small" type="warning" :title="file.reason">冲突</n-tag>
                        <n-tag v-else size="small" type="info">待整理</n-tag>
                      </td>
                    </tr>
                  </tbody>
                </n-table>
              </div>
              <n-empty v-else :description="previewFilter.trim() ? '没有匹配的改动项' : '本次没有需要改动的文件'" class="organize-empty" />
            </n-tab-pane>
            <n-tab-pane name="unrecognized" :tab="`未识别 (${unrecognizedList.length})`">
              <div class="organize-table organize-table-unrecognized" v-if="filteredUnrecognized.length">
                <n-table size="small" :single-line="false">
                  <thead>
                    <tr><th>文件名和路径</th><th>未识别原因</th></tr>
                  </thead>
                  <tbody>
                    <tr v-for="file in filteredUnrecognized.slice(pageStart, pageStart + pageSize)" :key="file.path">
                      <td><strong>{{ file.name }}</strong><div class="dim">{{ file.path }}</div></td>
                      <td>
                        <n-tag size="small" type="default" :bordered="false" class="unrecognized-tag">{{ file.reason }}</n-tag>
                      </td>
                    </tr>
                  </tbody>
                </n-table>
              </div>
              <n-empty v-else :description="previewFilter.trim() ? '没有匹配的未识别文件' : '全部视频均已识别'" class="organize-empty" />
            </n-tab-pane>
          </n-tabs>
        </template>
        <n-empty v-else :description="unchangedCount ? '当前目录文件均已规范，无需改动' : '未识别到可整理的影视文件'" class="organize-empty" />
        <p v-if="unchangedCount || conflictCount || organizeRun.progress.ambiguous_videos" class="dim organize-message">
          <template v-if="unchangedCount">已隐藏 {{ unchangedCount }} 项无需改动的文件。</template>
          <template v-if="conflictCount">其中 {{ conflictCount }} 项存在冲突，不会执行改动。</template>
          <template v-if="organizeRun.progress.ambiguous_videos">未识别中包含 {{ organizeRun.progress.ambiguous_videos }} 个有多个同名版本的视频，需核对具体版本。</template>
        </p>
      </template>
      <div v-else-if="organizeRun.status === 'applying'" class="organize-wait" role="status">
        <n-spin size="small" />
        <span v-if="organizeRun.progress?.stage === 'cleaning'">
          已核实 {{ organizeRun.changed || 0 }} 项变更 · 正在自动清理空旧目录…
        </span>
        <span v-else>
          正在整理网盘文件 · 已核实 {{ organizeRun.changed || 0 }} 项变更
        </span>
      </div>
      <template v-else-if="organizeRun.status === 'completed'">
        <n-alert v-if="organizeRun.cleaned_directories?.length" type="success" :bordered="false" class="organize-message">
          <details>
            <summary>已自动清理 {{ organizeRun.cleaned_directories.length }} 个旧目录（含仅残留少量封面/NFO/广告压缩包的目录）</summary>
            <div style="max-height: 16vh; overflow: auto">
              <div v-for="dir in organizeRun.cleaned_directories" :key="dir" class="organize-path">{{ dir }}</div>
            </div>
          </details>
        </n-alert>
        <n-alert v-if="organizeRun.retained_directories?.length" type="info" :bordered="false" class="organize-message">
          <details>
            <summary>另有 {{ organizeRun.retained_directories.length }} 个旧目录仍有其他文件（如未整理视频/字幕/大文件等），未自动删除</summary>
            <div style="max-height: 16vh; overflow: auto">
              <div v-for="dir in organizeRun.retained_directories" :key="dir" class="organize-path">{{ dir }}</div>
            </div>
          </details>
        </n-alert>
        <template v-if="cleanupReview">
          <details class="organize-message" open>
            <summary>可清理 {{ Object.keys(cleanupReview.directories).length }} 个旧目录（含清理后会变空的父目录）</summary>
            <div style="max-height: 18vh; overflow: auto">
              <div v-for="(_, dir) in cleanupReview.directories" :key="dir" class="organize-path">{{ dir }}</div>
            </div>
          </details>
          <p v-if="cleanupReview.unreadable" class="dim">{{ cleanupReview.unreadable }} 个目录未能核实。</p>
        </template>
        <p v-if="cleanupResult" role="status">{{ cleanupResult }}</p>
        <div class="organize-table" v-if="organizeRun.items.length">
          <n-table size="small" :single-line="false">
            <thead><tr><th>原文件名和路径</th><th>现文件名和路径</th></tr></thead>
            <tbody>
              <tr v-for="file in organizeRun.items.slice(pageStart, pageStart + pageSize)" :key="file.original_path">
                <td><strong>{{ file.original_name }}</strong><div class="dim">{{ file.original_path }}</div></td>
                <td><strong>{{ file.new_name }}</strong><div class="dim">{{ file.new_path }}</div></td>
              </tr>
            </tbody>
          </n-table>
        </div>
        <n-empty v-else :description="organizeRun.failed ? '暂无已核实的文件变更' : '本次没有文件变更'"
                 class="organize-empty" />
        <p v-if="organizeRun.skipped || organizeRun.failed" class="dim organize-message">
          跳过 {{ organizeRun.skipped }} 个视频，{{ organizeRun.failed }} 项未能完成或核实。
        </p>
      </template>
      <n-space v-if="rowCount > pageSize" justify="end" align="center" class="organize-message">
        <span class="dim">共 {{ rowCount }} 条</span>
        <n-pagination v-model:page="page" :page-size="pageSize" :item-count="rowCount" :page-slot="5" size="small" />
      </n-space>
    </template>
    <template #footer>
      <div class="organize-actions">
        <template v-if="organizeRun?.status === 'completed' && organizeRun.items.length">
          <n-button :loading="cleanupBusy" @click="reviewDirectories">检查旧目录</n-button>
          <n-button v-if="cleanupReview && Object.keys(cleanupReview.directories).length" type="error" ghost
                    :disabled="cleanupBusy" @click="cleanDirectories">确认清理 {{ Object.keys(cleanupReview.directories).length }} 个目录</n-button>
        </template>
        <n-button v-if="organizeRun?.status === 'scanning'" type="error" ghost
                  :loading="cancellingScan" @click="cancelScan">取消扫描</n-button>
        <n-button @click="onModalVisibility(false)">
          {{ organizeBusy ? '后台继续' : organizeRun?.status === 'ready' ? '取消' : '关闭' }}
        </n-button>
        <n-button v-if="organizeRun?.status === 'ready' || organizeRun?.status === 'applying'"
                  type="primary" :disabled="!changeCount" :loading="organizeBusy" @click="applyOrganization">
          确认整理{{ changeCount ? ` (${changeCount})` : '' }}
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { NAlert, NCard, NTable, NButton, NInput, NSpace, NBreadcrumb, NBreadcrumbItem, NPagination,
         NModal, NSpin, NTag, NEmpty, NTabs, NTabPane, useMessage, useDialog } from 'naive-ui'
import { api, fmtSize } from '../api'
import type { FileOrganizeRun } from '../api'
import { useViewport } from '../composables/useViewport'
import DriveLogo from '../components/DriveLogo.vue'

const { isMobile } = useViewport()
const route = useRoute()
const router = useRouter()
const message = useMessage()
const dialog = useDialog()
const path = ref((route.query.path as string) || '/')
const items = ref<any[]>([])
const loading = ref(false)
const newName = ref('')
const organizeRun = ref<FileOrganizeRun | null>(null)
const showOrganization = ref(false)
const organizeBusy = ref(false)
const cancellingScan = ref(false)
const backgroundPreview = ref(false)
const cleanupReview = ref<Awaited<ReturnType<typeof api.reviewEmptyDirectories>> | null>(null)
const cleanupBusy = ref(false)
const cleanupResult = ref('')

async function reviewDirectories() {
  const run = organizeRun.value
  if (!run || cleanupBusy.value) return
  cleanupBusy.value = true
  cleanupResult.value = ''
  cleanupReview.value = null
  try {
    const review = await api.reviewEmptyDirectories(run.id)
    if (organizeRun.value?.id === run.id) cleanupReview.value = review
  } catch (e: any) { message.error(e.message) } finally { cleanupBusy.value = false }
}

async function cleanDirectories() {
  const run = organizeRun.value
  const review = cleanupReview.value
  if (!run || !review || cleanupBusy.value) return
  cleanupBusy.value = true
  try {
    const result = await api.cleanEmptyDirectories(run.id, review.directories)
    if (organizeRun.value?.id === run.id) {
      cleanupReview.value = null
      cleanupResult.value = `已清理 ${result.removed.length} 个旧目录，保留 ${result.retained.length} 个，${result.unverified.length} 个未能核实。`
      void load()
    }
  } catch (e: any) { message.error(e.message) } finally { cleanupBusy.value = false }
}
const page = ref(1)
const pageSize = 50
const pageStart = computed(() => (page.value - 1) * pageSize)
const previewTab = ref<'changes' | 'unrecognized'>('changes')
const previewFilter = ref('')
const actionablePlan = computed(() =>
  (organizeRun.value?.plan || [])
    .filter(file => file.action !== 'unchanged')
    .sort((a, b) => (a.action === b.action ? 0 : a.action === 'change' ? -1 : 1))
)
const unchangedCount = computed(() =>
  (organizeRun.value?.plan || []).filter(file => file.action === 'unchanged').length
)
const conflictCount = computed(() =>
  (organizeRun.value?.plan || []).filter(file => file.action === 'conflict').length
)
const unrecognizedList = computed(() => organizeRun.value?.unrecognized || [])
const filteredActionablePlan = computed(() => {
  const q = previewFilter.value.trim().toLowerCase()
  if (!q) return actionablePlan.value
  return actionablePlan.value.filter(file =>
    file.original_name.toLowerCase().includes(q)
    || file.original_path.toLowerCase().includes(q)
    || file.new_name.toLowerCase().includes(q)
    || file.new_path.toLowerCase().includes(q)
    || (file.reason || '').toLowerCase().includes(q)
  )
})
const filteredUnrecognized = computed(() => {
  const q = previewFilter.value.trim().toLowerCase()
  if (!q) return unrecognizedList.value
  return unrecognizedList.value.filter(file =>
    file.name.toLowerCase().includes(q)
    || file.path.toLowerCase().includes(q)
    || (file.reason || '').toLowerCase().includes(q)
  )
})
watch([previewTab, previewFilter], () => { page.value = 1 })
const rowCount = computed(() => {
  const run = organizeRun.value
  if (run?.status === 'ready') {
    return previewTab.value === 'changes'
      ? filteredActionablePlan.value.length
      : filteredUnrecognized.value.length
  }
  return run?.status === 'completed' ? run.items.length : 0
})
const scanStage = computed(() => ({
  listing: '正在读取网盘目录', catalog: '正在按剧名和集号核对 TMDB',
  identifying: '正在分批识别并核对影片', checking: '正在检查目标路径冲突',
}[organizeRun.value?.progress.stage || 'listing']))
const changeCount = computed(() => organizeRun.value?.plan.filter(file => file.action === 'change').length || 0)
let organizeRequest: AbortController | undefined

const crumbs = computed(() => {
  const parts = path.value.split('/').filter(Boolean)
  const out = [{ name: '全部网盘', path: '/' }]
  let acc = ''
  for (const p of parts) { acc += '/' + p; out.push({ name: p, path: acc }) }
  return out
})

function joinMountSub(mountPath: string, subDir: string) {
  const mp = (mountPath || '').replace(/\/+$/, '')
  const sub = (subDir || '').trim()
  if (!sub || sub === '/') return mp || '/'
  return `${mp}${sub.startsWith('/') ? sub : '/' + sub}`
}

async function load() {
  loading.value = true
  const directory = path.value
  try {
    const d = await api.files(directory)
    if (directory === path.value) items.value = d.items
  } catch (e: any) { message.error(e.message) } finally {
    if (directory === path.value) loading.value = false
  }
}

async function watchOrganization(start: (signal: AbortSignal) => Promise<FileOrganizeRun>) {
  if (organizeBusy.value) return
  const controller = new AbortController()
  cleanupReview.value = null
  cleanupResult.value = ''
  organizeRequest = controller
  organizeBusy.value = true
  page.value = 1
  try {
    let run = await start(controller.signal)
    showOrganization.value = true
    while (run.status === 'scanning' || run.status === 'applying') {
      organizeRun.value = run
      await new Promise(resolve => window.setTimeout(resolve, 1000))
      if (controller.signal.aborted) return
      run = await api.fileOrganization(run.id, controller.signal)
    }
    organizeRun.value = run
    if (run.status === 'ready') {
      previewFilter.value = ''
      page.value = 1
      const hasActionable = run.plan.some(file => file.action !== 'unchanged')
      const hasUnrecognized = (run.unrecognized?.length || 0) > 0
      previewTab.value = hasActionable || !hasUnrecognized ? 'changes' : 'unrecognized'
    }
    if (run.status === 'completed') void load()
  } catch (error) {
    if (controller.signal.aborted) return
    showOrganization.value = false
    backgroundPreview.value = false
    message.error(error instanceof Error ? error.message : '无法读取整理结果')
  } finally {
    cancellingScan.value = false
    organizeBusy.value = false
    organizeRequest = undefined
  }
}

async function cancelScan() {
  const run = organizeRun.value
  const controller = organizeRequest
  if (run?.status !== 'scanning' || !controller || cancellingScan.value) return
  cancellingScan.value = true
  try {
    await api.cancelFileScan(run.id, controller.signal)
    // The existing poll publishes the final status, including a scan that just finished.
  } catch (error) {
    if (organizeRequest !== controller || controller.signal.aborted) return
    cancellingScan.value = false
    message.error(error instanceof Error ? error.message : '取消扫描失败，请重试')
  }
}

function scanOrganization() {
  if (organizeBusy.value || backgroundPreview.value && organizeRun.value?.path === path.value) {
    showOrganization.value = true
    backgroundPreview.value = false
    return
  }
  backgroundPreview.value = false
  const directory = path.value
  void watchOrganization(signal => api.scanFileOrganization(directory, signal))
}

function onModalVisibility(visible: boolean) {
  showOrganization.value = visible
  backgroundPreview.value = !visible && organizeBusy.value
}

function applyOrganization() {
  const run = organizeRun.value
  if (run?.status !== 'ready' || !changeCount.value) return
  void watchOrganization(signal => api.applyFileOrganization(run.id, signal))
}

function open(p: string) {
  path.value = p
  router.replace({ path: '/files', query: { path: p } })
  load()
}
function up() {
  const parts = path.value.split('/').filter(Boolean)
  parts.pop()
  open('/' + parts.join('/'))
}
async function mkdir() {
  if (!newName.value.trim()) return
  try {
    await api.mkdir(`${path.value}/${newName.value.trim()}`)
    newName.value = ''
    message.success('已创建')
    load()
  } catch (e: any) { message.error(e.message) }
}
function rename(f: any) {
  const input = window.prompt('新名称', f.name)
  if (!input || input === f.name) return
  api.rename(f.path, input).then(() => { message.success('已改名'); load() })
    .catch((e) => message.error(e.message))
}
function remove(f: any) {
  dialog.warning({
    title: '确认删除', content: `将删除「${f.name}」，网盘操作不可撤销。`,
    positiveText: '删除', negativeText: '取消',
    onPositiveClick: () => api.remove(f.path)
      .then(() => { message.success('已删除'); load() })
      .catch((e) => message.error(e.message))
  })
}
onMounted(async () => {
  void load()
  const preview = route.query.preview
  if (typeof preview === 'string' && /^[a-f0-9]{32}$/.test(preview)) {
    void watchOrganization(async signal => {
      const run = await api.fileOrganization(preview, signal)
      if (run.path !== path.value) throw new Error('该整理预览属于其他目录')
      return run
    })
  }
})
onBeforeUnmount(() => organizeRequest?.abort())
</script>

<style scoped>
.files-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.files-crumbs-scroll {
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  white-space: nowrap;
  scrollbar-width: none;
}
.files-crumbs-scroll::-webkit-scrollbar {
  display: none;
}
.files-toolbar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.files-mkdir-input {
  width: 150px;
}
.files-table-wrap {
  overflow-x: auto;
}

/* Mobile File List */
.files-mobile-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.files-mobile-item {
  border: 1px solid #e4e9f5;
  border-radius: 12px;
  background: #f8faff;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.files-mobile-mount-top {
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
}
.files-mobile-name-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.files-mobile-title {
  font-size: 14.5px;
  color: #1e293b;
}
.files-mobile-mount-acts {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid #e8edf7;
}
.files-mobile-shortcuts,
.files-mobile-btns {
  display: flex;
  align-items: center;
  gap: 6px;
}
.files-mobile-row-main {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  min-width: 0;
}
.files-mobile-row-main.clickable {
  cursor: pointer;
}
.files-mobile-icon {
  font-size: 20px;
  line-height: 1.2;
  flex-shrink: 0;
}
.files-mobile-info {
  flex: 1;
  min-width: 0;
}
.files-mobile-name {
  font-size: 14px;
  color: #1e293b;
  overflow-wrap: anywhere;
  line-height: 1.4;
}
.files-mobile-name.dir {
  color: #2546d4;
  font-weight: 600;
}
.files-mobile-sub {
  margin-top: 3px;
}
.files-mobile-row-acts {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  padding-top: 6px;
  border-top: 1px solid #e8edf7;
}

.name { cursor: default; display: inline-flex; align-items: center; gap: 6px; }
.name.dir { cursor: pointer; color: #2546d4; font-weight: 500; }
.dim { color: #8a8d93; font-size: 12px; }
:global(.organize-modal) { width: min(1000px, calc(100vw - 24px)); }
.organize-scope { margin: 0 0 12px; color: #64616d; overflow-wrap: anywhere; }
.organize-table { max-height: 54vh; overflow: auto; }
.organize-table th, .organize-table td { width: 46%; overflow-wrap: anywhere; vertical-align: top; }
.organize-table .organize-state, .organize-table td:nth-child(3) { width: 8%; white-space: nowrap; }
.organize-table-unrecognized th:first-child, .organize-table-unrecognized td:first-child { width: 62%; }
.organize-table-unrecognized th:nth-child(2), .organize-table-unrecognized td:nth-child(2) { width: 38%; }
.organize-table strong { font-weight: 600; }
.organize-table .dim { margin-top: 4px; }
.organize-tabs { margin-top: 4px; }
.organize-filter { width: 220px; }
.conflict-reason { margin-top: 4px; color: #d97706; font-size: 12px; }
.unrecognized-tag { white-space: normal; height: auto; padding: 2px 8px; line-height: 1.5; }
.organize-actions { display: flex; justify-content: flex-end; flex-wrap: wrap; gap: 8px; }
.organize-message { margin: 12px 0 0; }
.organize-message details { max-height: 20vh; overflow: auto; }
.organize-message summary { cursor: pointer; }
.organize-path { overflow-wrap: anywhere; margin-top: 4px; }
.organize-empty { margin: 24px 0; }
.organize-wait { display: flex; align-items: center; justify-content: center; gap: 12px; min-height: 110px; }

@media (max-width: 768px) {
  .files-card :deep(.n-card-header) {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }

  .files-card :deep(.n-card-header__main) {
    min-width: 0;
  }

  .files-toolbar {
    width: 100%;
    gap: 6px;
  }

  .files-mkdir-input {
    flex: 1 1 140px;
    width: auto;
    min-width: 0;
  }

  .organize-filter {
    width: 150px;
  }

  .organize-table :deep(table) {
    min-width: 520px;
  }
}
</style>
