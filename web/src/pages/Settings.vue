<template>
  <n-card :bordered="false" size="small" title="系统设置" class="settings-card">
    <n-tabs :value="activeTab" type="line" animated @update:value="onTabChange">
      <n-tab-pane v-if="isAdmin" name="conn" tab="连接">
        <StorageSettings />
      </n-tab-pane>

      <n-tab-pane v-if="isAdmin" name="rename" tab="命名模板">
        <n-form
          :label-placement="isMobile ? 'top' : 'left'"
          :label-width="isMobile ? undefined : 140"
          style="max-width: 720px"
        >
          <n-form-item label="电影">
            <n-input v-model:value="f.movie_rename" />
          </n-form-item>
          <n-form-item label="剧集">
            <n-input v-model:value="f.tv_rename" />
          </n-form-item>
          <n-form-item>
            <n-button type="primary" :loading="saving" @click="saveRename">保存</n-button>
          </n-form-item>
        </n-form>
        <n-alert type="info" :bordered="false" style="max-width: 720px">
          变量：{{ '{' }}{{ '{' }}title{{ '}' }}{{ '}' }} {{ '{' }}{{ '{' }}year{{ '}' }}{{ '}' }}
          {{ '{' }}{{ '{' }}season{{ '}' }}{{ '}' }} {{ '{' }}{{ '{' }}episode{{ '}' }}{{ '}' }}
        </n-alert>
      </n-tab-pane>

      <n-tab-pane v-if="isAdmin" name="ai" tab="AI 服务" display-directive="show:lazy">
        <AiSettings />
      </n-tab-pane>

      <n-tab-pane name="users" :tab="isAdmin ? '用户管理' : '账号安全'" display-directive="show:lazy">
        <UserSettings />
      </n-tab-pane>

      <n-tab-pane name="about" tab="关于">
        <n-descriptions
          :column="1"
          :label-placement="isMobile ? 'top' : 'left'"
          bordered
          size="small"
          style="max-width: 620px"
        >
          <n-descriptions-item label="版本">CloudPilot 0.3.1</n-descriptions-item>
          <n-descriptions-item label="存储层">原生多网盘直连（夸克 / 百度网盘 / 阿里云盘），无需外部 OpenList</n-descriptions-item>
          <n-descriptions-item label="资源来源">PanSou（内嵌二进制聚合搜索）</n-descriptions-item>
          <n-descriptions-item label="转存">夸克 / 百度 / 阿里云盘原生分享转存 + AI 分集优选</n-descriptions-item>
          <n-descriptions-item label="特点">全云端多网盘管理，文件不落本地磁盘</n-descriptions-item>
        </n-descriptions>
      </n-tab-pane>
    </n-tabs>
  </n-card>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  NAlert, NButton, NCard, NDescriptions, NDescriptionsItem,
  NForm, NFormItem, NInput, NTabPane, NTabs, useMessage
} from 'naive-ui'
import { api } from '../api'
import { useViewport } from '../composables/useViewport'
import AiSettings from '../components/AiSettings.vue'
import StorageSettings from '../components/StorageSettings.vue'
import UserSettings from '../components/UserSettings.vue'

const { isMobile } = useViewport()
const route = useRoute()
const router = useRouter()
const f = reactive({ movie_rename: '', tv_rename: '' })
const saving = ref(false)
const isAdmin = ref(true)
const activeTab = ref('conn')
const message = useMessage()

function resolveTab(raw: unknown, admin: boolean): string {
  const val = typeof raw === 'string' ? raw : ''
  const allowed = admin ? ['conn', 'rename', 'ai', 'users', 'about'] : ['users', 'about']
  if (allowed.includes(val)) return val
  return admin ? 'conn' : 'users'
}

function onTabChange(tab: string) {
  activeTab.value = tab
  const nextQuery = tab === (isAdmin.value ? 'conn' : 'users') ? {} : { tab }
  router.replace({ path: '/settings', query: nextQuery })
}

watch(
  () => route.query.tab,
  (tab) => {
    activeTab.value = resolveTab(tab, isAdmin.value)
  },
  { immediate: true }
)

async function load() {
  try {
    const me = await api.me()
    isAdmin.value = Boolean(me.super_user)
    activeTab.value = resolveTab(route.query.tab, isAdmin.value)
    if (!isAdmin.value) return
    const d = await api.settings()
    f.movie_rename = d.movie_rename || ''
    f.tv_rename = d.tv_rename || ''
  } catch (e: any) {
    message.error(e.message)
  }
}

async function saveRename() {
  saving.value = true
  try {
    await api.saveSettings({ movie_rename: f.movie_rename, tv_rename: f.tv_rename })
    message.success('已保存命名模板')
  } catch (e: any) {
    message.error(e.message)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<style scoped>
@media (max-width: 768px) {
  .settings-card :deep(.n-card-header) {
    padding: 12px 12px 8px;
  }
  .settings-card :deep(.n-card__content) {
    padding: 0 12px 14px;
  }
}
</style>
