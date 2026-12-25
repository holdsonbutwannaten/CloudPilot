<template>
  <n-spin :show="loading">
    <div v-if="loadError" class="ai-load-error">
      <n-alert type="error" :bordered="false">{{ loadError }}</n-alert>
      <n-button size="small" @click="load">重新加载</n-button>
    </div>

    <div v-else-if="settings" class="ai-workspace">
      <div class="ai-layout">
        <aside class="ai-rail" aria-labelledby="ai-providers-heading">
          <h2 id="ai-providers-heading">服务商</h2>
          <n-input
            v-model:value="providerQuery" size="small" clearable placeholder="搜索服务商"
            :input-props="{ 'aria-label': '搜索服务商' }"
          >
            <template #prefix><n-icon :component="SearchOutline" aria-hidden="true" /></template>
          </n-input>

          <div class="ai-rail-list">
            <section v-if="matchedProfiles.length" class="ai-provider-group" aria-label="已配置">
              <h3>已配置</h3>
              <button
                v-for="profile in matchedProfiles" :key="profile.id" type="button" class="ai-provider"
                :aria-pressed="!showRouting && selectedKey === profileKey(profile.id)"
                :disabled="locked" @click="openProfile(profile)"
              >
                <AiProviderLogo :provider="profile.provider" :size="28" aria-hidden="true" />
                <span class="ai-provider-text">
                  <strong :title="profile.name">{{ profile.name }}</strong>
                  <small :title="profile.model">{{ profile.model }}</small>
                </span>
                <span v-if="savedRole(profile.id)" class="ai-role">{{ savedRole(profile.id) }}</span>
              </button>
            </section>

            <section v-if="matchedPresets.length" class="ai-provider-group" aria-label="服务商预设">
              <h3>服务商预设</h3>
              <button
                v-for="provider in matchedPresets" :key="provider.id" type="button" class="ai-provider"
                :aria-pressed="!showRouting && selectedKey === presetKey(provider.id)"
                :disabled="locked" @click="openPreset(provider)"
              >
                <AiProviderLogo :provider="provider.id" :size="28" aria-hidden="true" />
                <span class="ai-provider-text"><strong :title="provider.label">{{ provider.label }}</strong></span>
                <n-icon class="ai-provider-chevron" :component="ChevronForwardOutline" aria-hidden="true" />
              </button>
            </section>
            <p v-if="!matchedProfiles.length && !matchedPresets.length" class="ai-search-empty">
              未找到匹配的服务商
            </p>
          </div>

          <div class="ai-rail-footer">
            <n-button block secondary type="primary" size="small" :disabled="locked" @click="openCustom">
              <template #icon><n-icon :component="AddOutline" /></template>
              添加自定义服务商
            </n-button>
          </div>
        </aside>

        <section class="ai-detail" aria-labelledby="ai-detail-heading">
          <header class="ai-detail-header">
            <span v-if="showRouting" class="ai-mark ai-mark-large" aria-hidden="true">
              <n-icon :component="GitBranchOutline" size="24" />
            </span>
            <AiProviderLogo v-else-if="draft" :provider="draft.provider" :size="46" aria-hidden="true" />
            <div class="ai-detail-title">
              <h2 id="ai-detail-heading">{{ showRouting ? '订阅模型' : editorTitle }}</h2>
              <p v-if="showRouting">设置订阅选片使用的主模型和备用顺序</p>
              <p v-else-if="draft">{{ editorSubtitle }}</p>
            </div>
            <n-button v-if="showRouting" size="small" :disabled="locked" @click="showRouting = false">
              <template #icon><n-icon :component="ArrowBackOutline" /></template>
              返回服务商
            </n-button>
            <n-button v-else size="small" :disabled="locked" @click="showRouting = true">
              <template #icon><n-icon :component="GitBranchOutline" /></template>
              订阅模型
            </n-button>
          </header>

          <n-form v-if="showRouting" class="ai-form" :disabled="locked" @submit.prevent="saveRouting">
            <div class="ai-section ai-routing">
              <n-form-item label="主模型" :show-feedback="false">
                <n-select
                  aria-label="主模型" :value="primaryId" :options="profileOptions" clearable
                  :render-label="renderProfileOption"
                  :disabled="locked || !profileOptions.length" placeholder="选择主模型" @update:value="setPrimary"
                />
              </n-form-item>
              <section class="ai-fallback-section" aria-labelledby="ai-fallback-heading">
                <div class="ai-section-heading">
                  <h3 id="ai-fallback-heading">备用模型</h3>
                  <p>主模型不可用时，按列表顺序尝试。</p>
                </div>
                <ol v-if="fallbackIds.length" class="ai-fallbacks">
                  <li v-for="(id, index) in fallbackIds" :key="id">
                    <span class="ai-fallback-position">{{ index + 1 }}</span>
                    <AiProviderLogo :provider="profileById.get(id)?.provider" :size="20" aria-hidden="true" />
                    <span class="ai-fallback-name">{{ profileById.get(id)?.name }}</span>
                    <div class="ai-fallback-actions">
                      <n-button
                        size="tiny" quaternary :aria-label="`${profileById.get(id)?.name} 上移`"
                        :disabled="locked || index === 0" @click="moveFallback(index, -1)"
                      ><n-icon :component="ChevronUpOutline" aria-hidden="true" /></n-button>
                      <n-button
                        size="tiny" quaternary :aria-label="`${profileById.get(id)?.name} 下移`"
                        :disabled="locked || index === fallbackIds.length - 1" @click="moveFallback(index, 1)"
                      ><n-icon :component="ChevronDownOutline" aria-hidden="true" /></n-button>
                      <n-button
                        size="tiny" quaternary :aria-label="`移除备用模型 ${profileById.get(id)?.name}`"
                        :disabled="locked" @click="removeFallback(id)"
                      ><n-icon :component="CloseOutline" aria-hidden="true" /></n-button>
                    </div>
                  </li>
                </ol>
                <n-select
                  aria-label="添加备用模型" :value="null" :options="fallbackOptions"
                  :render-label="renderProfileOption"
                  :disabled="locked || !fallbackOptions.length" placeholder="添加备用模型" @update:value="addFallback"
                />
              </section>
              <p v-if="!profileOptions.length" class="ai-muted">保存服务商配置后即可选择订阅模型。</p>
            </div>
            <footer class="ai-footer">
              <n-button type="primary" attr-type="submit" :loading="saving" :disabled="locked || !routingChanged">
                保存模型顺序
              </n-button>
            </footer>
          </n-form>

          <n-form v-else-if="editor && draft" class="ai-form" :disabled="locked" @submit.prevent="saveProfile">
            <section class="ai-section ai-connection" aria-labelledby="ai-connection-heading">
              <div class="ai-section-heading">
                <n-icon :component="OptionsOutline" aria-hidden="true" />
                <h3 id="ai-connection-heading">连接设置</h3>
              </div>
              <div :class="['ai-fields', showBaseUrlField ? 'ai-endpoint-fields' : 'ai-single-field']">
                <n-form-item label="API Key" :show-feedback="false">
                  <n-input
                    :value="draft.api_key || ''" :disabled="locked || draft.api_key === ''"
                    type="password" show-password-on="click"
                    :input-props="{ 'aria-label': 'API Key', autocomplete: 'new-password' }"
                    :placeholder="savedKeyPlaceholder" @update:value="editKey"
                  />
                </n-form-item>
                <n-form-item v-if="showBaseUrlField" label="Base URL" required :show-feedback="false">
                  <n-input
                    :value="draft.base_url" placeholder="https://api.example.com/v1"
                    :input-props="{ 'aria-label': 'Base URL', spellcheck: false }"
                    @focus="baseUrlFocused = true" @blur="baseUrlFocused = false"
                    @update:value="changeBaseUrl"
                  />
                </n-form-item>
              </div>
              <n-checkbox
                v-if="draft.api_key_set" class="ai-clear-key" :checked="draft.api_key === ''"
                @update:checked="clearKey"
              >清除已保存的密钥</n-checkbox>
              <div v-if="showCustomFields" class="ai-fields ai-profile-fields">
                <n-form-item label="配置名称" required :show-feedback="false">
                  <n-input v-model:value="draft.name" :input-props="{ 'aria-label': '配置名称' }" />
                </n-form-item>
                <n-form-item label="协议" :show-feedback="false">
                  <n-select aria-label="协议" :value="draft.protocol" :options="protocolOptions" @update:value="changeProtocol" />
                </n-form-item>
              </div>
            </section>

            <section class="ai-section ai-models" aria-labelledby="ai-models-heading">
              <div class="ai-models-header">
                <div class="ai-section-heading">
                  <n-icon :component="CubeOutline" aria-hidden="true" />
                  <h3 id="ai-models-heading">模型</h3>
                  <span v-if="editor.models.length && !editor.manual" class="ai-muted">{{ editor.models.length }} 个</span>
                </div>
                <div class="ai-model-actions">
                  <n-button
                    size="small" text type="primary" :disabled="locked" @click="editor.manual = !editor.manual"
                  >{{ editor.manual ? '使用模型列表' : '手动输入模型 ID' }}</n-button>
                  <n-button
                    size="small" :disabled="locked || !modelConnection" :loading="editor.loadingModels"
                    @click="syncModels"
                  >
                    <template #icon><n-icon :component="SyncOutline" /></template>
                    同步模型
                  </n-button>
                </div>
              </div>

              <n-input
                v-if="editor.manual" :value="draft.model" :disabled="locked" placeholder="输入模型 ID"
                :input-props="{ 'aria-label': '模型 ID', spellcheck: false }" @update:value="setModel"
              />
              <template v-else>
                <n-input
                  v-if="editor.models.length" v-model:value="editor.modelQuery" size="small" clearable
                  placeholder="搜索模型 ID" :input-props="{ 'aria-label': '搜索模型 ID' }" @keydown.enter.prevent
                >
                  <template #prefix><n-icon :component="SearchOutline" aria-hidden="true" /></template>
                </n-input>
                <ul v-if="visibleModels.length" class="ai-catalog" aria-label="可选模型">
                  <li v-for="model in visibleModels" :key="model">
                    <button
                      type="button" class="ai-model-option" :aria-pressed="draft.model.trim() === model"
                      :disabled="locked" @click="setModel(model)"
                    >
                      <n-icon :component="CubeOutline" aria-hidden="true" />
                      <span>{{ model }}</span>
                      <n-icon v-if="draft.model.trim() === model" :component="CheckmarkCircleOutline" aria-hidden="true" />
                    </button>
                  </li>
                </ul>
                <p v-else class="ai-catalog-empty" role="status">
                  {{ modelHint }}
                </p>
                <p v-if="editor.modelError" class="ai-model-error" role="status">{{ editor.modelError }}</p>
              </template>
            </section>

            <footer class="ai-footer">
              <n-popconfirm v-if="savedProfile" @positive-click="removeProfile">
                <template #trigger>
                  <n-button size="small" quaternary type="error" class="ai-delete" :disabled="locked">
                    <template #icon><n-icon :component="TrashOutline" /></template>
                    移除配置
                  </n-button>
                </template>
                确认移除「{{ savedProfile.name }}」？
              </n-popconfirm>
              <div class="ai-footer-actions">
                <n-button v-if="savedProfile && profileChanged" size="small" quaternary :disabled="locked" @click="resetProfile">
                  撤销修改
                </n-button>
                <span v-if="editor.testResult" class="ai-test-result" role="status">
                  <n-icon :component="CheckmarkCircleOutline" aria-hidden="true" />{{ editor.testResult }}
                </span>
                <n-button size="small" :loading="testing" :disabled="locked" @click="testProfile">测试连接</n-button>
                <n-button
                  size="small" type="primary" attr-type="submit" :loading="saving" :disabled="locked || !profileChanged"
                >保存配置</n-button>
              </div>
            </footer>
          </n-form>
        </section>
      </div>
    </div>
  </n-spin>
</template>

<script setup lang="ts">
import { computed, h, onMounted, reactive, ref, watch } from 'vue'
import {
  NAlert, NButton, NCheckbox, NForm, NFormItem, NIcon, NInput, NPopconfirm, NSelect, NSpin,
  type SelectOption, useMessage
} from 'naive-ui'
import {
  AddOutline, ArrowBackOutline, CheckmarkCircleOutline, ChevronDownOutline, ChevronForwardOutline,
  ChevronUpOutline, CloseOutline, CubeOutline, GitBranchOutline, OptionsOutline, SearchOutline, SyncOutline, TrashOutline
} from '@vicons/ionicons5'
import AiProviderLogo from './AiProviderLogo.vue'
import {
  api, type AiModelConnectionInput, type AiProfile, type AiProfileInput, type AiProtocol,
  type AiProvider, type AiSettings, type AiSettingsInput
} from '../api'

type ProfileDraft = AiProfile & Pick<AiProfileInput, 'api_key'>
interface ProviderEditor {
  profile: ProfileDraft
  models: string[]
  modelQuery: string
  modelError: string
  loadingModels: boolean
  autoLookup: boolean
  manual: boolean
  keyOrigin: string
  testResult: string
}

const protocolLabels: Record<AiProtocol, string> = {
  openai_chat: 'OpenAI Chat Completions', openai_responses: 'OpenAI Responses',
  anthropic: 'Claude Messages', gemini: 'Gemini'
}
const protocolOptions = Object.entries(protocolLabels).map(([value, label]) => ({ value, label }))
const customProvider: AiProvider = { id: 'custom', label: '自定义服务商', protocol: 'openai_chat', base_url: '' }
const localProviders = new Set(['ollama', 'lmstudio'])
const optionalKeyProviders = new Set(['custom', ...localProviders])

const message = useMessage()
const settings = ref<AiSettings | null>(null)
const editors = reactive(new Map<string, ProviderEditor>())
const selectedKey = ref('')
const providerQuery = ref('')
const showRouting = ref(false)
const primaryId = ref<string | null>(null)
const fallbackIds = ref<string[]>([])
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const testing = ref(false)
const locked = computed(() => saving.value || testing.value)
const baseUrlFocused = ref(false)
const modelRefresh = ref(0)

const profileKey = (id: string) => `profile:${id}`
const presetKey = (id: string) => `preset:${id}`
const profiles = computed(() => settings.value?.profiles ?? [])
const profileById = computed(() => new Map(profiles.value.map(profile => [profile.id, profile])))
const presets = computed(() => (settings.value?.providers ?? []).filter(provider => provider.id !== customProvider.id))
const presetById = computed(() => new Map(presets.value.map(provider => [provider.id, provider])))
const providerById = computed(() => new Map([...presets.value, customProvider].map(provider => [provider.id, provider])))
const providerLabel = (id: string) => providerById.value.get(id)?.label ?? id
const renderProfileOption = (option: SelectOption) => {
  const profile = profileById.value.get(String(option.value ?? ''))
  return h(
    'span',
    { style: 'display:inline-flex;align-items:center;gap:8px;min-width:0;' },
    [
      h(AiProviderLogo, { provider: profile?.provider ?? '', size: 18, 'aria-hidden': 'true' }),
      h('span', { style: 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;' }, String(option.label ?? ''))
    ]
  )
}
const providerFilter = computed(() => providerQuery.value.trim().toLowerCase())
const matchedProfiles = computed(() => profiles.value.filter(profile =>
  [profile.name, profile.model, profile.provider, providerLabel(profile.provider)]
    .some(text => text.toLowerCase().includes(providerFilter.value))
))
const matchedPresets = computed(() => presets.value.filter(provider =>
  [provider.label, provider.id].some(text => text.toLowerCase().includes(providerFilter.value))
))
const editor = computed(() => editors.get(selectedKey.value))
const draft = computed(() => editor.value?.profile)
const savedProfile = computed(() => {
  const current = draft.value
  return current ? profileById.value.get(current.id) : undefined
})
const isOfficialPreset = computed(() => Boolean(draft.value && presetById.value.has(draft.value.provider)))
const showBaseUrlField = computed(() => Boolean(draft.value && (!isOfficialPreset.value || localProviders.has(draft.value.provider))))
const showCustomFields = computed(() => Boolean(draft.value && !isOfficialPreset.value))
const editorTitle = computed(() => draft.value?.name.trim() || providerLabel(draft.value?.provider ?? customProvider.id))
const editorSubtitle = computed(() => {
  if (!draft.value) return ''
  const label = providerLabel(draft.value.provider)
  const protocol = protocolLabels[draft.value.protocol]
  const base = editorTitle.value === label ? protocol : `${label} · ${protocol}`
  return !showBaseUrlField.value && draft.value.base_url ? `${base} · ${draft.value.base_url}` : base
})
const profileOptions = computed(() => profiles.value.map(profile => ({ label: profile.name, value: profile.id })))
const fallbackOptions = computed(() => profileOptions.value.filter(option =>
  option.value !== primaryId.value && !fallbackIds.value.includes(option.value)
))
const routingChanged = computed(() => {
  const saved = settings.value
  return Boolean(saved && (saved.primary_id !== primaryId.value || saved.fallback_ids.length !== fallbackIds.value.length
    || saved.fallback_ids.some((id, index) => id !== fallbackIds.value[index])))
})
const profileChanged = computed(() => {
  const field = draft.value
  const saved = savedProfile.value
  if (!field || !saved) return Boolean(field)
  return field.api_key !== undefined || field.name.trim() !== saved.name || field.provider !== saved.provider
    || field.protocol !== saved.protocol || field.base_url.trim() !== saved.base_url || field.model.trim() !== saved.model
})
const modelConnection = computed<AiModelConnectionInput | null>(() => {
  if (!draft.value || showRouting.value) return null
  const { id, protocol, base_url, api_key } = draft.value
  const baseUrl = base_url.trim()
  if (!apiOrigin(baseUrl)) return null
  return { id, protocol, base_url: baseUrl, ...(api_key === undefined ? {} : { api_key: api_key.trim() }) }
})
const visibleModels = computed(() => {
  if (!editor.value || !draft.value) return []
  const { models, modelQuery } = editor.value
  const current = draft.value.model.trim()
  const ids = current && !models.includes(current) ? [current, ...models] : models
  const query = modelQuery.trim().toLowerCase()
  return query ? ids.filter(id => id.toLowerCase().includes(query)) : ids
})
const modelHint = computed(() => {
  if (editor.value?.loadingModels) return '正在获取模型…'
  if (editor.value?.modelQuery.trim()) return '未找到匹配的模型'
  if (editor.value?.modelError) return '可以重新同步，或手动输入模型 ID。'
  if (!modelConnection.value) return '填写 Base URL 后可获取模型。'
  if (draft.value?.api_key_set || optionalKeyProviders.has(draft.value?.provider ?? '')) {
    return '同步服务商提供的模型，或手动输入模型 ID。'
  }
  return '填写 API Key 后自动获取模型。'
})
const savedKeyCanBeReused = computed(() => {
  const saved = savedProfile.value
  const profile = draft.value
  return Boolean(saved?.api_key_set && profile && saved.protocol === profile.protocol
    && apiOrigin(saved.base_url) === apiOrigin(profile.base_url))
})
const savedKeyPlaceholder = computed(() => {
  if (draft.value?.api_key === '') return '保存配置时清除'
  if (!draft.value?.api_key_set) {
    return optionalKeyProviders.has(draft.value?.provider ?? '') ? '可选，按服务商要求填写' : '输入 API Key'
  }
  return savedKeyCanBeReused.value ? '已保存，留空继续使用' : '输入新密钥，或勾选清除'
})

function apiOrigin(baseUrl: string) {
  const value = baseUrl.trim()
  if (!/^https?:\/\/[^/?#]/i.test(value) || /[\s\\?#]/.test(value)) return ''
  try {
    const url = new URL(value)
    return url.username || url.password ? '' : url.origin
  } catch {
    return ''
  }
}

function canAutoLookup(current: ProviderEditor, connection: AiModelConnectionInput) {
  if (connection.api_key) return true
  if (current.profile.api_key_set && connection.api_key === undefined) return savedKeyCanBeReused.value
  return optionalKeyProviders.has(current.profile.provider)
}

watch([modelConnection, baseUrlFocused, modelRefresh], ([connection, focused, refresh], [, , previousRefresh], onCleanup) => {
  const current = editor.value
  const requested = refresh !== previousRefresh
  if (!current || !connection || focused || (!requested && (!current.autoLookup || !canAutoLookup(current, connection)))) return

  const controller = new AbortController()
  current.loadingModels = true
  current.modelError = ''
  const timer = window.setTimeout(async () => {
    try {
      if (connection.api_key) current.keyOrigin = apiOrigin(connection.base_url)
      const { models } = await api.listAiModels(connection, controller.signal)
      if (controller.signal.aborted) return
      current.models = models
      if (!models.length) current.modelError = '服务商未返回可选模型'
    } catch (error) {
      if (!controller.signal.aborted) current.modelError = errorMessage(error, '获取模型列表失败')
    } finally {
      if (!controller.signal.aborted) {
        current.loadingModels = false
        current.autoLookup = false
      }
    }
  }, requested ? 0 : 550)
  onCleanup(() => {
    window.clearTimeout(timer)
    controller.abort()
    current.loadingModels = false
  })
})

function errorMessage(error: unknown, fallback: string) {
  return error instanceof Error ? error.message : fallback
}

function newEditor(profile: ProfileDraft): ProviderEditor {
  return {
    profile: { ...profile }, models: [], modelQuery: '', modelError: '', loadingModels: false,
    autoLookup: false, manual: false, keyOrigin: '', testResult: ''
  }
}

function activate(key: string) {
  baseUrlFocused.value = false
  selectedKey.value = key
  showRouting.value = false
}

function openProfile(profile: AiProfile) {
  const key = profileKey(profile.id)
  if (!editors.has(key)) editors.set(key, newEditor(profile))
  activate(key)
}

function openPreset(provider: AiProvider) {
  const key = presetKey(provider.id)
  if (!editors.has(key)) {
    editors.set(key, newEditor({
      id: crypto.randomUUID?.() ?? crypto.getRandomValues(new Uint32Array(4)).join('-'),
      name: provider.id === customProvider.id ? '' : provider.label,
      provider: provider.id, protocol: provider.protocol, base_url: provider.base_url,
      model: '', api_key_set: false
    }))
  }
  activate(key)
}

function openCustom() {
  providerQuery.value = ''
  openPreset(customProvider)
}

function openFirstProvider() {
  const first = profiles.value[0]
  if (first) openProfile(first)
  else openPreset(presets.value[0] ?? customProvider)
}

function resetProfile() {
  const saved = savedProfile.value
  if (!saved) return
  editors.delete(selectedKey.value)
  openProfile(saved)
}

function loadRouting() {
  primaryId.value = settings.value?.primary_id ?? null
  fallbackIds.value = [...(settings.value?.fallback_ids ?? [])]
}

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    settings.value = await api.aiSettings()
    loadRouting()
    openFirstProvider()
  } catch (error) {
    loadError.value = errorMessage(error, '加载 AI 设置失败')
  } finally {
    loading.value = false
  }
}

function resetCatalog(current: ProviderEditor, autoLookup: boolean) {
  current.models = []
  current.modelQuery = ''
  current.modelError = ''
  current.testResult = ''
  current.autoLookup = autoLookup
}

function updateConnection(baseUrl: string, protocol: AiProtocol) {
  const current = editor.value
  if (!current) return
  const profile = current.profile
  const protocolChanged = profile.protocol !== protocol
  const addressChanged = profile.base_url.trim().replace(/\/+$/, '') !== baseUrl.trim().replace(/\/+$/, '')
  if (protocolChanged || addressChanged) {
    if (profile.api_key && (protocolChanged || (current.keyOrigin && current.keyOrigin !== apiOrigin(baseUrl)))) {
      delete profile.api_key
      current.keyOrigin = ''
    }
    profile.model = ''
    resetCatalog(current, true)
  }
  profile.base_url = baseUrl
  profile.protocol = protocol
}

function changeBaseUrl(baseUrl: string) {
  if (draft.value) updateConnection(baseUrl, draft.value.protocol)
}

function changeProtocol(protocol: AiProtocol) {
  if (draft.value) updateConnection(draft.value.base_url, protocol)
}

function editKey(value: string) {
  const current = editor.value
  if (!current) return
  current.keyOrigin = value ? apiOrigin(current.profile.base_url) : ''
  if (value) current.profile.api_key = value
  else delete current.profile.api_key
  resetCatalog(current, Boolean(value.trim()))
}

function clearKey(clear: boolean) {
  const current = editor.value
  if (!current) return
  current.keyOrigin = ''
  if (clear) current.profile.api_key = ''
  else delete current.profile.api_key
  resetCatalog(current, false)
}

function setModel(model: string) {
  if (!editor.value || !draft.value) return
  if (draft.value.model !== model) editor.value.testResult = ''
  draft.value.model = model
}

function syncModels() {
  if (!editor.value) return
  editor.value.manual = false
  modelRefresh.value++
}

function savedRole(id: string) {
  if (settings.value?.primary_id === id) return '主模型'
  if (settings.value?.fallback_ids.includes(id)) return '备用'
  return ''
}

function setPrimary(id: string | null) {
  primaryId.value = id
  if (id) removeFallback(id)
}

function addFallback(id: string) {
  if (fallbackOptions.value.some(option => option.value === id)) fallbackIds.value.push(id)
}

function removeFallback(id: string) {
  fallbackIds.value = fallbackIds.value.filter(item => item !== id)
}

function moveFallback(index: number, offset: number) {
  const target = index + offset
  if (target < 0 || target >= fallbackIds.value.length) return
  const [id] = fallbackIds.value.splice(index, 1)
  fallbackIds.value.splice(target, 0, id)
}

function profileInput({ api_key_set, ...profile }: ProfileDraft): AiProfileInput {
  return { ...profile, name: profile.name.trim(), base_url: profile.base_url.trim(), model: profile.model.trim() }
}

function isComplete(profile: AiProfileInput) {
  if (profile.name && profile.base_url && profile.model) return true
  if (!profile.name || !profile.base_url) {
    message.warning(showCustomFields.value ? '请填写配置名称、Base URL 并选择模型' : '请填写 Base URL 并选择模型')
  } else {
    message.warning('请选择或输入模型 ID')
  }
  return false
}

async function testProfile() {
  const current = editor.value
  if (!current || locked.value) return
  const input = profileInput(current.profile)
  if (!isComplete(input)) return
  testing.value = true
  current.testResult = ''
  try {
    const result = await api.testAiProfile(input)
    current.testResult = `连接正常（${result.latency_ms} ms）`
  } catch (error) {
    message.error(errorMessage(error, '测试连接失败'))
  } finally {
    testing.value = false
  }
}

async function persist(config: AiSettingsInput) {
  saving.value = true
  try {
    settings.value = await api.saveAiSettings(config)
    return true
  } catch (error) {
    message.error(errorMessage(error, '保存 AI 设置失败'))
    return false
  } finally {
    saving.value = false
  }
}

async function saveProfile() {
  const current = editor.value
  const saved = settings.value
  if (!current || !saved || locked.value || !profileChanged.value) return
  const input = profileInput(current.profile)
  if (!isComplete(input)) return
  const rows = saved.profiles.map(profile => profile.id === input.id ? input : profileInput(profile))
  if (!savedProfile.value) rows.push(input)
  const key = selectedKey.value
  if (!await persist({ profiles: rows, primary_id: saved.primary_id, fallback_ids: saved.fallback_ids })) return
  const stored = profileById.value.get(input.id)
  if (stored) {
    editors.delete(key)
    editors.set(profileKey(stored.id), {
      ...newEditor(stored), models: current.models, manual: current.manual, testResult: current.testResult
    })
    openProfile(stored)
  }
  message.success('已保存服务商配置')
}

async function removeProfile() {
  const profile = savedProfile.value
  const saved = settings.value
  if (!profile || !saved || locked.value) return
  const id = profile.id
  if (!await persist({
    profiles: saved.profiles.filter(item => item.id !== id).map(profileInput),
    primary_id: saved.primary_id === id ? null : saved.primary_id,
    fallback_ids: saved.fallback_ids.filter(item => item !== id)
  })) return
  editors.delete(profileKey(id))
  if (primaryId.value === id) primaryId.value = null
  removeFallback(id)
  openFirstProvider()
  message.success('已移除服务商配置')
}

async function saveRouting() {
  if (locked.value || !routingChanged.value) return
  if (!await persist({
    profiles: profiles.value.map(profileInput), primary_id: primaryId.value, fallback_ids: fallbackIds.value
  })) return
  loadRouting()
  message.success('已保存模型顺序')
}

onMounted(load)
</script>

<style scoped>
.ai-workspace {
  --ai-line: #e4e9f5;
  --ai-accent: #2546d4;
  --ai-tint: #ebf0ff;
  --ai-muted: #64748b;
  max-width: 1280px;
  container: ai-settings / inline-size;
}
.ai-layout {
  display: grid;
  grid-template-columns: minmax(216px, 248px) minmax(0, 1fr);
  min-height: 560px;
  overflow: hidden;
  border: 1px solid var(--ai-line);
  border-radius: 16px;
  background: #fff;
}
.ai-rail {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 16px 12px 12px;
  background: #f8faff;
  border-right: 1px solid var(--ai-line);
}
.ai-rail h2 { margin: 0 4px 10px; font-size: 15px; font-weight: 700; }
.ai-rail-list {
  flex: 1;
  min-height: 0;
  max-height: clamp(350px, 51vh, 560px);
  margin-top: 10px;
  overflow-y: auto;
  scrollbar-width: thin;
  scrollbar-color: #cbd8e6 transparent;
}
.ai-provider-group h3 {
  margin: 8px 8px 5px;
  color: var(--ai-muted);
  font-size: 12px;
  font-weight: 600;
}
.ai-provider-group + .ai-provider-group { margin-top: 12px; }
.ai-provider {
  display: flex;
  align-items: center;
  width: 100%;
  min-width: 0;
  gap: 9px;
  margin-bottom: 2px;
  padding: 6px 7px;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: inherit;
  text-align: left;
  font: inherit;
  cursor: pointer;
}
.ai-provider:hover, .ai-model-option:hover { background: #f4f7ff; }
.ai-provider[aria-pressed='true'], .ai-model-option[aria-pressed='true'] {
  border-color: #ccd9ff;
  background: var(--ai-tint);
  color: #1e3a9e;
}
.ai-provider:focus-visible, .ai-model-option:focus-visible {
  outline: 2px solid var(--ai-accent);
  outline-offset: -2px;
}
.ai-provider:disabled, .ai-model-option:disabled { cursor: default; opacity: .64; }
.ai-provider-text { flex: 1; min-width: 0; }
.ai-provider-text strong, .ai-provider-text small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-provider-text strong { font-size: 13px; font-weight: 630; }
.ai-provider-text small { color: var(--ai-muted); font-size: 11px; }
.ai-provider-chevron { color: #7b8899; }
.ai-role {
  padding: 1px 5px;
  border-radius: 5px;
  background: #ebf0ff;
  color: #1e3a9e;
  font-size: 10px;
  white-space: nowrap;
}
.ai-mark {
  display: inline-grid;
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  place-items: center;
  border-radius: 8px;
  background: #ebf0ff;
  color: #2546d4;
}
.ai-mark-large { width: 46px; height: 46px; border-radius: 13px; }
.ai-rail-footer { margin-top: auto; padding-top: 12px; border-top: 1px solid var(--ai-line); }
.ai-search-empty { padding: 0 8px; color: var(--ai-muted); font-size: 12px; }

.ai-detail, .ai-form { display: flex; flex-direction: column; min-width: 0; }
.ai-detail-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding: 17px 22px;
  border-bottom: 1px solid var(--ai-line);
  background: linear-gradient(112deg, #f4f7ff, #fff 69%);
}
.ai-detail-title { flex: 1; min-width: 0; }
.ai-detail-title h2 {
  margin: 0;
  color: #1e293b;
  font-size: 21px;
  font-weight: 720;
  line-height: 1.35;
  overflow-wrap: anywhere;
}
.ai-detail-title p { margin: 3px 0 0; color: var(--ai-muted); font-size: 12px; overflow-wrap: anywhere; }
.ai-form { flex: 1; }
.ai-section { padding: 16px 22px; }
.ai-section + .ai-section { border-top: 1px solid var(--ai-line); }
.ai-section-heading { display: flex; align-items: center; gap: 7px; }
.ai-section-heading > .n-icon { color: var(--ai-accent); font-size: 16px; }
.ai-section-heading h3 { margin: 0; color: #1e293b; font-size: 15px; font-weight: 700; }
.ai-section-heading p { margin: 0; color: var(--ai-muted); font-size: 12px; }
.ai-connection > .ai-section-heading { margin-bottom: 12px; }
.ai-fields { display: grid; gap: 10px 13px; }
.ai-fields > * { min-width: 0; }
.ai-single-field { grid-template-columns: minmax(0, 440px); }
.ai-endpoint-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
.ai-profile-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); margin-top: 10px; }
.ai-clear-key { margin-top: 9px; font-size: 12px; }
.ai-models-header, .ai-model-actions, .ai-footer, .ai-footer-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}
.ai-models-header { justify-content: space-between; margin-bottom: 10px; }
.ai-models .n-input { max-width: 440px; }
.ai-muted { color: var(--ai-muted); font-size: 12px; }
.ai-catalog {
  max-height: 225px;
  overflow-y: auto;
  list-style: none;
  margin: 8px 0 0;
  padding: 3px;
  border: 1px solid var(--ai-line);
  border-radius: 10px;
  scrollbar-width: thin;
}
.ai-catalog li + li { margin-top: 2px; }
.ai-model-option {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  width: 100%;
  gap: 8px;
  min-height: 34px;
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: 7px;
  background: transparent;
  color: #3f3653;
  text-align: left;
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.ai-model-option span { overflow-wrap: anywhere; }
.ai-model-option .n-icon { color: var(--ai-accent); }
.ai-catalog-empty {
  margin: 8px 0 0;
  padding: 14px;
  border: 1px dashed #d9e1f2;
  border-radius: 10px;
  background: #f8faff;
  color: var(--ai-muted);
  font-size: 13px;
}
.ai-model-error { margin: 8px 0 0; color: #a33a51; font-size: 12px; overflow-wrap: anywhere; }
.ai-footer {
  justify-content: flex-end;
  margin-top: auto;
  padding: 12px 22px;
  border-top: 1px solid var(--ai-line);
  background: #f9fbff;
}
.ai-footer-actions { justify-content: flex-end; }
.ai-delete { margin-right: auto; }
.ai-test-result { display: inline-flex; align-items: center; gap: 4px; color: #227b55; font-size: 12px; }
.ai-routing { width: 100%; max-width: 720px; }
.ai-fallback-section { margin-top: 20px; }
.ai-fallback-section > .ai-section-heading { flex-wrap: wrap; margin-bottom: 10px; }
.ai-fallbacks { list-style: none; margin: 0 0 10px; padding: 0; }
.ai-fallbacks li {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 5px;
  padding: 6px 8px;
  border: 1px solid var(--ai-line);
  border-radius: 8px;
  background: #f8faff;
}
.ai-fallback-position { min-width: 18px; color: var(--ai-accent); font-size: 12px; text-align: center; }
.ai-fallback-name { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.ai-fallback-actions { display: flex; flex-wrap: wrap; }
.ai-load-error { display: grid; justify-items: start; gap: 10px; }

@container ai-settings (max-width: 950px) {
  .ai-layout { grid-template-columns: minmax(186px, 212px) minmax(0, 1fr); }
  .ai-profile-fields { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@container ai-settings (max-width: 680px) {
  .ai-layout { grid-template-columns: minmax(0, 1fr); min-height: 0; }
  .ai-rail { border-right: 0; border-bottom: 1px solid var(--ai-line); }
  .ai-rail-list { max-height: 215px; }
  .ai-rail-footer { margin-top: 8px; }
}
@container ai-settings (max-width: 560px) {
  .ai-detail-header, .ai-section, .ai-footer { padding-right: 13px; padding-left: 13px; }
  .ai-endpoint-fields, .ai-profile-fields { grid-template-columns: minmax(0, 1fr); }
  .ai-detail-header > .n-button { margin-left: auto; }
}
</style>
