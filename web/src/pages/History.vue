<template>
  <n-card :bordered="false" size="small" title="转存历史">
    <template #header-extra><n-button size="small" @click="load">刷新</n-button></template>

    <!-- Desktop Table View -->
    <div v-if="!isMobile" class="history-table-wrap">
      <n-table :single-line="false" size="small">
        <thead>
          <tr>
            <th style="width: 18%">剧集 / 标题</th>
            <th style="width: 24%">来源资源</th>
            <th>文件变更与云盘路径</th>
            <th style="width: 90px">状态</th>
            <th style="width: 155px">时间</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in items" :key="t.id">
            <td>
              <div class="title-cell">
                <strong :title="t.title || t.url">{{ t.title || t.url }}</strong>
                <n-space :size="4" style="margin-top: 4px">
                  <n-tag size="tiny">{{ t.source }}</n-tag>
                  <n-tag v-if="t.resolution" size="tiny" :type="t.resolution >= 2160 ? 'success' : 'info'">
                    {{ t.resolution >= 2160 ? '4K' : `${t.resolution}p` }}
                  </n-tag>
                  <n-tag v-if="t.action === 'upgrade'" size="tiny" type="warning">升级替换</n-tag>
                </n-space>
              </div>
            </td>
            <td>
              <div class="source-cell">
                <div v-if="t.source_title" class="source-title" :title="t.source_title">{{ t.source_title }}</div>
                <a v-if="t.url" :href="t.url" target="_blank" rel="noopener noreferrer" class="share-link" :title="t.url">
                  {{ t.url }}
                </a>
                <span v-else class="dim">—</span>
              </div>
            </td>
            <td>
              <div v-if="t.filename || t.original_name || t.target_path" class="detail-cell">
                <div v-if="t.original_name && t.filename && t.original_name !== t.filename" class="detail-row">
                  <span class="label">原名：</span>
                  <span class="orig">{{ t.original_name }}</span>
                </div>
                <div v-if="t.filename" class="detail-row">
                  <span class="label">{{ t.original_name && t.original_name !== t.filename ? '改名：' : '文件：' }}</span>
                  <strong class="renamed">{{ t.filename }}</strong>
                </div>
                <div v-if="t.target_path" class="detail-row path-row">
                  <span class="label">目录：</span>
                  <code class="path-code" :title="t.target_path">{{ targetDir(t) }}</code>
                </div>
              </div>
              <div v-else class="dim">{{ t.errmsg || '—' }}</div>
            </td>
            <td>
              <n-tag size="tiny" :type="statusTagType(t.status)">{{ statusText(t.status) }}</n-tag>
            </td>
            <td class="dim">{{ new Date(t.created * 1000).toLocaleString() }}</td>
          </tr>
        </tbody>
      </n-table>
    </div>

    <!-- Mobile Card List View -->
    <div v-else-if="items.length" class="history-mobile-list">
      <article v-for="t in items" :key="t.id" class="history-mobile-card">
        <div class="history-mobile-top">
          <strong class="history-mobile-title">{{ t.title || t.url }}</strong>
          <n-tag size="tiny" :type="statusTagType(t.status)">{{ statusText(t.status) }}</n-tag>
        </div>

        <div class="history-mobile-tags">
          <n-tag size="tiny">{{ t.source }}</n-tag>
          <n-tag v-if="t.resolution" size="tiny" :type="t.resolution >= 2160 ? 'success' : 'info'">
            {{ t.resolution >= 2160 ? '4K' : `${t.resolution}p` }}
          </n-tag>
          <n-tag v-if="t.action === 'upgrade'" size="tiny" type="warning">升级替换</n-tag>
          <span class="history-mobile-time dim">{{ new Date(t.created * 1000).toLocaleString() }}</span>
        </div>

        <div v-if="t.filename || t.original_name || t.target_path" class="detail-cell">
          <div v-if="t.original_name && t.filename && t.original_name !== t.filename" class="detail-row">
            <span class="label">原名：</span>
            <span class="orig">{{ t.original_name }}</span>
          </div>
          <div v-if="t.filename" class="detail-row">
            <span class="label">{{ t.original_name && t.original_name !== t.filename ? '改名：' : '文件：' }}</span>
            <strong class="renamed">{{ t.filename }}</strong>
          </div>
          <div v-if="t.target_path" class="detail-row path-row">
            <span class="label">目录：</span>
            <code class="path-code">{{ targetDir(t) }}</code>
          </div>
        </div>
        <div v-else-if="t.errmsg" class="dim">{{ t.errmsg }}</div>

        <div v-if="t.source_title || t.url" class="history-mobile-source">
          <div v-if="t.source_title" class="source-title">{{ t.source_title }}</div>
          <a v-if="t.url" :href="t.url" target="_blank" rel="noopener noreferrer" class="share-link">
            {{ t.url }}
          </a>
        </div>
      </article>
    </div>

    <n-empty v-if="!items.length" description="还没有转存记录" style="margin: 30px 0" />
  </n-card>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { NCard, NTable, NTag, NButton, NEmpty, NSpace } from 'naive-ui'
import { api, type TransferHistoryItem } from '../api'
import { useViewport } from '../composables/useViewport'

const { isMobile } = useViewport()
const items = ref<TransferHistoryItem[]>([])
function statusText(s: string) {
  return ({ success: '成功', failed: '失败', pending: '进行中', existing: '已在网盘' } as Record<string, string>)[s] || s
}
function statusTagType(s: string): 'info' | 'success' | 'error' | 'warning' {
  if (s === 'existing') return 'info'
  if (s === 'success') return 'success'
  if (s === 'failed') return 'error'
  return 'warning'
}
function targetDir(t: TransferHistoryItem) {
  const full = (t.target_path || '').trim()
  if (!full) return ''
  if (t.filename && full.endsWith(`/${t.filename}`)) {
    return full.slice(0, full.length - t.filename.length - 1) || '/'
  }
  const idx = full.lastIndexOf('/')
  return idx > 0 ? full.slice(0, idx) : full
}
async function load() { items.value = (await api.history()).items || [] }
onMounted(load)
</script>

<style scoped>
.title-cell { word-break: break-word; }
.source-cell { font-size: 12px; display: flex; flex-direction: column; gap: 3px; }
.source-title {
  color: #3f3f46;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.share-link {
  color: #2546d4;
  text-decoration: none;
  word-break: break-all;
  font-size: 11px;
}
.share-link:hover { text-decoration: underline; }
.detail-cell { font-size: 12px; display: flex; flex-direction: column; gap: 3px; }
.detail-row { word-break: break-all; line-height: 1.45; }
.label { color: #8b8b96; margin-right: 2px; }
.orig { color: #6b7280; }
.renamed { color: #16a34a; font-weight: 500; }
.path-row { margin-top: 1px; }
.path-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 11px;
  color: #4b5563;
  background: #f4f6fc;
  padding: 1px 5px;
  border-radius: 4px;
}
.dim { color: #8b8b96; font-size: 12px; }

.history-table-wrap {
  overflow-x: auto;
}
.history-mobile-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.history-mobile-card {
  border: 1px solid #e4e9f5;
  border-radius: 12px;
  background: #f8faff;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}
.history-mobile-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}
.history-mobile-title {
  font-size: 14px;
  color: #1e293b;
  overflow-wrap: anywhere;
  line-height: 1.35;
}
.history-mobile-tags {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.history-mobile-time {
  margin-left: auto;
  font-size: 11.5px;
}
.history-mobile-source {
  padding-top: 7px;
  border-top: 1px solid #e8edf7;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
</style>
