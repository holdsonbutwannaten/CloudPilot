<template>
  <div class="ol-conn-page">
    <!-- Section 1: OpenList-style Native Cloud Drive Mounts -->
    <section class="ol-panel">
      <header class="ol-header">
        <div class="ol-header-left">
          <div class="ol-title-row">
            <h2 class="ol-title">网盘存储</h2>
            <span class="ol-count-pill">已挂载 {{ mounts.length }}</span>
            <span class="ol-sub-badge">原生直连 · 无需 OpenList</span>
          </div>
          <p class="ol-subtitle">
            参考 OpenList 存储挂载模式管理全部网盘，每个网盘独立配置电影/电视剧目录；仪表盘容量展示「主选网盘」空间。
          </p>
        </div>

        <div class="ol-header-actions">
          <n-select
            v-model:value="driverFilter"
            size="small"
            clearable
            placeholder="全部驱动"
            :options="driverFilterOptions"
            class="ol-filter-select"
          />
          <n-input
            v-model:value="searchQuery"
            size="small"
            clearable
            placeholder="搜索名称或挂载路径"
            class="ol-search-input"
          >
            <template #prefix><n-icon :component="SearchOutline" /></template>
          </n-input>
          <n-button-group v-if="!isMobile" size="small">
            <n-button :type="viewMode === 'grid' ? 'primary' : 'default'" ghost @click="viewMode = 'grid'" title="卡片视图">
              <template #icon><n-icon :component="GridOutline" /></template>
            </n-button>
            <n-button :type="viewMode === 'table' ? 'primary' : 'default'" ghost @click="viewMode = 'table'" title="列表视图">
              <template #icon><n-icon :component="ListOutline" /></template>
            </n-button>
          </n-button-group>
          <n-button size="small" :loading="checkingAll" :disabled="!mounts.length" @click="checkAllMounts">
            <template #icon><n-icon :component="RefreshOutline" /></template>
            检测全部
          </n-button>
          <n-button size="small" type="primary" @click="openAdd()">
            <template #icon><n-icon :component="AddOutline" /></template>
            添加网盘
          </n-button>
        </div>
      </header>

      <n-spin :show="loading">
        <!-- Empty State: Quick-add cards for Quark, Baidu, Aliyun -->
        <div v-if="!loading && !mounts.length" class="ol-empty">
          <div class="ol-empty-title">还没有接入网盘</div>
          <p class="ol-empty-desc">选择一个网盘驱动快速挂载，即可在文件管理、仪表盘和影视订阅中使用：</p>
          <div class="ol-quick-drivers">
            <button
              v-for="drv in drivers"
              :key="drv.id"
              type="button"
              class="ol-quick-driver"
              @click="openAdd(drv.id)"
            >
              <DriveLogo :driver="drv.id" :size="40" :fallback-text="drv.icon_text" :tone="drv.tone" :alt="drv.label" />
              <span class="ol-quick-copy">
                <strong>{{ drv.label }}</strong>
                <small>{{ drv.description }}</small>
              </span>
              <span class="ol-quick-cta">+ 接入</span>
            </button>
          </div>
        </div>

        <!-- Card Grid View (OpenList Grid Layout) -->
        <div v-else-if="viewMode === 'grid' || isMobile" class="ol-card-grid">
          <article
            v-for="m in filteredMounts"
            :key="m.id"
            class="ol-mount-card"
            :class="{ 'is-primary': m.is_primary, 'is-disabled': m.disabled }"
          >
            <div class="ol-card-top">
              <div class="ol-card-ident">
                <DriveLogo :driver="m.driver" :size="40" :fallback-text="m.icon_text" :tone="m.tone" :alt="m.driver_label" />
                <div class="ol-card-titles">
                  <div class="ol-card-name-row">
                    <strong class="ol-card-name" :title="m.name">{{ m.name }}</strong>
                    <n-tag v-if="m.is_primary" size="tiny" type="primary" :bordered="false">★ 主选网盘</n-tag>
                  </div>
                  <button
                    type="button"
                    class="ol-mount-path"
                    :disabled="m.disabled"
                    :title="m.disabled ? '已禁用' : `在文件管理中打开 ${m.mount_path}`"
                    @click="openInFiles(m.mount_path)"
                  >
                    {{ m.mount_path }}
                  </button>
                </div>
              </div>
              <div class="ol-card-badges">
                <n-tag size="tiny" :bordered="false" class="ol-driver-tag">{{ m.driver_label }}</n-tag>
                <n-tooltip v-if="m.status === 'error' && m.status_error" trigger="hover">
                  <template #trigger>
                    <n-tag size="tiny" type="error" :bordered="false">异常</n-tag>
                  </template>
                  {{ m.status_error }}
                </n-tooltip>
                <n-tag v-else-if="m.disabled" size="tiny" :bordered="false">已禁用</n-tag>
                <n-tag v-else-if="m.status === 'work'" size="tiny" type="success" :bordered="false">正常</n-tag>
                <n-tag v-else size="tiny" type="warning" :bordered="false">未检测</n-tag>
              </div>
            </div>

            <!-- Inline Capacity Bar -->
            <div v-if="capacities[m.id]?.available" class="ol-cap-box">
              <div class="ol-cap-meta">
                <span>已用 {{ fmtSize(capacities[m.id].used) }} / {{ fmtSize(capacities[m.id].total) }}</span>
                <strong>{{ (capacities[m.id].percent || 0).toFixed(1) }}%</strong>
              </div>
              <div class="ol-cap-track">
                <div class="ol-cap-fill" :style="{ width: Math.min(100, capacities[m.id].percent || 0) + '%' }"></div>
              </div>
            </div>
            <div v-else-if="m.status === 'error' && m.status_error" class="ol-error-banner" :title="m.status_error">
              {{ m.status_error }}
            </div>

            <!-- Configured Media Directories -->
            <div class="ol-media-dirs">
              <div class="ol-dir-pill" :title="`电影目录：${m.movie_dir}`">
                <span class="ol-dir-tag">电影</span>
                <code>{{ m.movie_dir }}</code>
              </div>
              <div class="ol-dir-pill" :title="`电视剧目录：${m.tv_dir}`">
                <span class="ol-dir-tag">剧集</span>
                <code>{{ m.tv_dir }}</code>
              </div>
            </div>

            <p v-if="m.remark" class="ol-remark" :title="m.remark">{{ m.remark }}</p>

            <!-- Footer Actions -->
            <div class="ol-card-footer">
              <div class="ol-card-left-acts">
                <n-switch
                  size="small"
                  :value="!m.disabled"
                  :loading="busyId === m.id"
                  @update:value="(val: boolean) => toggleMount(m, !val)"
                />
                <span class="ol-order-meta">序号 {{ m.order }}</span>
              </div>
              <div class="ol-card-right-acts">
                <n-button
                  v-if="!m.is_primary && !m.disabled"
                  size="tiny"
                  quaternary
                  type="primary"
                  :loading="busyId === m.id"
                  @click="setPrimary(m)"
                >
                  设为主盘
                </n-button>
                <n-button size="tiny" quaternary :loading="testingId === m.id" @click="testSavedMount(m)">
                  测试
                </n-button>
                <n-button size="tiny" quaternary @click="openEdit(m)">编辑</n-button>
                <n-button size="tiny" quaternary @click="openCopy(m)">复制</n-button>
                <n-popconfirm @positive-click="removeMount(m)">
                  <template #trigger>
                    <n-button size="tiny" quaternary type="error">删除</n-button>
                  </template>
                  确认删除网盘挂载「{{ m.name }}（{{ m.mount_path }}）」？不会删除网盘内的实际文件。
                </n-popconfirm>
              </div>
            </div>
          </article>
        </div>

        <!-- Table View (OpenList Table Layout) -->
        <div v-else class="ol-table-wrap">
          <n-table :single-line="false" size="small">
            <thead>
              <tr>
                <th>挂载路径 / 名称</th>
                <th style="width: 110px">驱动</th>
                <th>媒体目录（电影 / 剧集）</th>
                <th style="width: 110px">状态</th>
                <th style="width: 72px">排序</th>
                <th style="width: 280px">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="m in filteredMounts" :key="m.id" :class="{ 'row-disabled': m.disabled }">
                <td>
                  <div class="ol-tbl-mount">
                    <DriveLogo :driver="m.driver" :size="32" :fallback-text="m.icon_text" :tone="m.tone" :alt="m.driver_label" />
                    <div>
                      <div class="ol-tbl-title">
                        <button type="button" class="ol-mount-path" :disabled="m.disabled" @click="openInFiles(m.mount_path)">
                          {{ m.mount_path }}
                        </button>
                        <n-tag v-if="m.is_primary" size="tiny" type="primary" :bordered="false">主盘</n-tag>
                      </div>
                      <div class="ol-tbl-sub">{{ m.name }}<span v-if="m.remark"> · {{ m.remark }}</span></div>
                    </div>
                  </div>
                </td>
                <td><n-tag size="tiny" :bordered="false">{{ m.driver_label }}</n-tag></td>
                <td>
                  <div class="ol-tbl-dirs">
                    <span>🎬 {{ m.movie_dir }}</span>
                    <span>📺 {{ m.tv_dir }}</span>
                  </div>
                </td>
                <td>
                  <n-tooltip v-if="m.status === 'error' && m.status_error" trigger="hover">
                    <template #trigger>
                      <n-tag size="tiny" type="error" :bordered="false">异常</n-tag>
                    </template>
                    {{ m.status_error }}
                  </n-tooltip>
                  <n-tag v-else-if="m.disabled" size="tiny" :bordered="false">已禁用</n-tag>
                  <n-tag v-else-if="m.status === 'work'" size="tiny" type="success" :bordered="false">正常</n-tag>
                  <n-tag v-else size="tiny" type="warning" :bordered="false">未检测</n-tag>
                </td>
                <td>{{ m.order }}</td>
                <td>
                  <n-space :size="4">
                    <n-button v-if="!m.is_primary && !m.disabled" size="tiny" quaternary type="primary" @click="setPrimary(m)">主盘</n-button>
                    <n-button size="tiny" quaternary :loading="testingId === m.id" @click="testSavedMount(m)">测试</n-button>
                    <n-button size="tiny" quaternary @click="openEdit(m)">编辑</n-button>
                    <n-button size="tiny" quaternary @click="openCopy(m)">复制</n-button>
                    <n-button size="tiny" quaternary @click="toggleMount(m, !m.disabled)">
                      {{ m.disabled ? '启用' : '禁用' }}
                    </n-button>
                    <n-popconfirm @positive-click="removeMount(m)">
                      <template #trigger>
                        <n-button size="tiny" quaternary type="error">删除</n-button>
                      </template>
                      确认删除「{{ m.name }}」？
                    </n-popconfirm>
                  </n-space>
                </td>
              </tr>
            </tbody>
          </n-table>
        </div>

        <n-empty
          v-if="!loading && mounts.length && !filteredMounts.length"
          description="没有匹配的网盘挂载"
          style="padding: 36px 0"
        />
      </n-spin>
    </section>

    <!-- Section 2: Core Services (PanSou & TMDB) -->
    <section class="ol-panel ol-services-panel">
      <header class="ol-services-header">
        <div>
          <h3 class="ol-services-title">搜索与元数据服务</h3>
          <p class="ol-subtitle">用于资源聚合搜索（PanSou）和海报、分集元数据刮削（TMDB）。</p>
        </div>
      </header>

      <n-form
        :label-placement="isMobile ? 'top' : 'left'"
        :label-width="isMobile ? undefined : 130"
        class="ol-services-form"
      >
        <div class="ol-grid-2">
          <n-form-item label="PanSou 地址">
            <n-input v-model:value="baseCfg.pansou_url" placeholder="http://127.0.0.1:8888" />
          </n-form-item>
          <n-form-item label="TMDB API Key">
            <n-input
              v-model:value="baseCfg.tmdb_api_key"
              type="password"
              show-password-on="click"
              :placeholder="baseMeta.tmdb_api_key_set ? '已设置，留空不修改' : '到 themoviedb.org 免费申请'"
            />
          </n-form-item>
        </div>
        <div class="ol-services-actions">
          <n-button size="small" type="primary" :loading="savingBase" @click="saveBaseConfig">保存服务设置</n-button>
          <n-button size="small" :loading="testingPansou" @click="testPansou">测试 PanSou</n-button>
        </div>
      </n-form>
    </section>

    <!-- OpenList-style Add / Edit Storage Modal -->
    <n-modal
      v-model:show="showEditor"
      preset="card"
      :title="editingId ? `编辑网盘 · ${draft.name || activeSpec?.label || ''}` : '添加网盘挂载'"
      style="width: min(760px, calc(100vw - 32px))"
      :mask-closable="!savingMount"
    >
      <div class="ol-editor-body">
        <!-- 1. Driver Picker -->
        <div class="ol-form-sec">
          <div class="ol-sec-label">1. 选择网盘驱动</div>
          <div class="ol-driver-cards">
            <button
              v-for="drv in drivers"
              :key="drv.id"
              type="button"
              class="ol-driver-option"
              :class="{ active: draft.driver === drv.id }"
              @click="selectDriver(drv.id)"
            >
              <DriveLogo :driver="drv.id" :size="32" :fallback-text="drv.icon_text" :tone="drv.tone" :alt="drv.label" />
              <span class="ol-driver-opt-text">
                <strong>{{ drv.label }}</strong>
                <small>{{ drv.supports_ai_episode_transfer ? 'AI 分集优选 + 转存 + 容量' : '分享转存 + 文件管理 + 容量' }}</small>
              </span>
            </button>
          </div>
          <p v-if="activeSpec" class="ol-field-help">{{ activeSpec.description }}</p>
        </div>

        <!-- 2. OpenList Common Mount Fields -->
        <div class="ol-form-sec">
          <div class="ol-sec-label">2. 挂载基础配置</div>
          <div class="ol-grid-2">
            <div>
              <n-form-item label="挂载路径" required :show-feedback="false">
                <n-input v-model:value="draft.mount_path" placeholder="/夸克网盘" />
              </n-form-item>
              <div class="ol-field-help">显示在文件管理根目录 `/` 下的虚拟挂载名，须唯一。</div>
            </div>
            <div>
              <n-form-item label="显示名称" required :show-feedback="false">
                <n-input v-model:value="draft.name" placeholder="例如：夸克主盘" />
              </n-form-item>
              <div class="ol-field-help">用于仪表盘、订阅选盘和连接列表展示。</div>
            </div>
          </div>
          <div class="ol-grid-3" style="margin-top: 10px">
            <div>
              <n-form-item label="排序序号" :show-feedback="false">
                <n-input-number v-model:value="draft.order" :min="0" :max="9999" style="width: 100%" />
              </n-form-item>
            </div>
            <div>
              <n-form-item label="缓存过期（分钟）" :show-feedback="false">
                <n-input-number v-model:value="draft.cache_expiration" :min="0" :max="10080" style="width: 100%" />
              </n-form-item>
            </div>
            <div>
              <n-form-item label="设为主选网盘" :show-feedback="false">
                <n-switch v-model:value="draft.is_primary" :disabled="draft.disabled" />
                <span class="ol-switch-hint">仪表盘展示容量</span>
              </n-form-item>
            </div>
          </div>
          <div style="margin-top: 10px">
            <n-form-item label="备注" :show-feedback="false">
              <n-input v-model:value="draft.remark" placeholder="可选：账号备注或用途说明" />
            </n-form-item>
          </div>
        </div>

        <!-- 3. Driver-Specific Dynamic Fields (OpenList Addition Schema) -->
        <div v-if="activeSpec" class="ol-form-sec">
          <div class="ol-sec-label">3. {{ activeSpec.label }}认证与参数</div>
          <div class="ol-dyn-fields">
            <template v-for="field in visibleDriverFields" :key="field.name">
              <div class="ol-dyn-row">
                <n-form-item :label="field.label" :required="field.required" :show-feedback="false">
                  <n-select
                    v-if="field.type === 'select'"
                    v-model:value="draft.addition[field.name]"
                    :options="field.options || []"
                  />
                  <n-switch
                    v-else-if="field.type === 'bool'"
                    v-model:value="draft.addition[field.name]"
                  />
                  <n-input-number
                    v-else-if="field.type === 'number'"
                    v-model:value="draft.addition[field.name]"
                    style="width: 100%"
                  />
                  <n-input
                    v-else-if="field.type === 'text'"
                    v-model:value="draft.addition[field.name]"
                    type="textarea"
                    :rows="3"
                    :disabled="field.secret && clearedSecrets.has(field.name)"
                    :placeholder="fieldPlaceholder(field)"
                  />
                  <n-input
                    v-else-if="field.type === 'password'"
                    v-model:value="draft.addition[field.name]"
                    type="password"
                    show-password-on="click"
                    :disabled="field.secret && clearedSecrets.has(field.name)"
                    :placeholder="fieldPlaceholder(field)"
                  />
                  <n-input
                    v-else
                    v-model:value="draft.addition[field.name]"
                    :placeholder="fieldPlaceholder(field)"
                  />
                </n-form-item>
                <div class="ol-field-meta">
                  <span v-if="field.help" class="ol-field-help">{{ field.help }}</span>
                  <n-checkbox
                    v-if="field.secret && isSecretSaved(field.name)"
                    size="small"
                    :checked="clearedSecrets.has(field.name)"
                    @update:checked="(v: boolean) => toggleClearSecret(field.name, v)"
                  >
                    清除已保存凭据
                  </n-checkbox>
                </div>
              </div>
            </template>
          </div>
        </div>

        <!-- 4. Media Library Directories (Movie & TV dirs with interactive cloud browser) -->
        <div class="ol-form-sec ol-media-sec">
          <div class="ol-sec-label">4. 电影与电视剧目录设置</div>
          <p class="ol-field-help" style="margin: 0 0 10px">
            填好上方网盘凭据后，可直接点击「浏览选择」实时读取网盘里的文件夹来指定电影和电视剧存放目录。
          </p>
          <div class="ol-grid-2">
            <n-form-item label="电影目录" required :show-feedback="false">
              <n-input-group>
                <n-input v-model:value="draft.movie_dir" placeholder="/影视/电影" />
                <n-button @click="openDirPicker('movie')">浏览选择</n-button>
              </n-input-group>
            </n-form-item>
            <n-form-item label="电视剧目录" required :show-feedback="false">
              <n-input-group>
                <n-input v-model:value="draft.tv_dir" placeholder="/影视/电视剧" />
                <n-button @click="openDirPicker('tv')">浏览选择</n-button>
              </n-input-group>
            </n-form-item>
          </div>
        </div>

        <!-- 5. Collapsible OpenList Advanced Options -->
        <n-collapse>
          <n-collapse-item title="高级选项（排序 / 提取 / 启停）" name="adv">
            <div class="ol-grid-3">
              <n-form-item label="排序字段" :show-feedback="false">
                <n-select
                  v-model:value="draft.order_by"
                  clearable
                  placeholder="默认"
                  :options="[
                    { label: '名称', value: 'name' },
                    { label: '大小', value: 'size' },
                    { label: '修改时间', value: 'modified' }
                  ]"
                />
              </n-form-item>
              <n-form-item label="排序方向" :show-feedback="false">
                <n-select
                  v-model:value="draft.order_direction"
                  clearable
                  placeholder="默认"
                  :options="[
                    { label: '升序', value: 'asc' },
                    { label: '降序', value: 'desc' }
                  ]"
                />
              </n-form-item>
              <n-form-item label="禁用此挂载" :show-feedback="false">
                <n-switch v-model:value="draft.disabled" />
              </n-form-item>
            </div>
          </n-collapse-item>
        </n-collapse>

        <n-alert v-if="draftTestMsg" :type="draftTestOk ? 'success' : 'error'" :bordered="false">
          {{ draftTestMsg }}
        </n-alert>
      </div>

      <template #footer>
        <div class="ol-editor-footer">
          <n-button size="small" :loading="testingDraft" @click="testDraft">测试连接</n-button>
          <div class="ol-editor-footer-right">
            <n-button size="small" :disabled="savingMount" @click="showEditor = false">取消</n-button>
            <n-button size="small" type="primary" :loading="savingMount" @click="saveMount">
              {{ editingId ? '保存修改' : '添加挂载' }}
            </n-button>
          </div>
        </div>
      </template>
    </n-modal>

    <!-- Live Cloud Folder Browser Modal -->
    <CloudDirPicker
      v-model:show="dirPicker.show"
      :title="dirPicker.target === 'movie' ? '选择电影存放目录' : '选择电视剧存放目录'"
      :storage-id="editingId || undefined"
      :driver="draft.driver"
      :addition="buildAdditionPayload()"
      :initial-path="dirPicker.target === 'movie' ? draft.movie_dir : draft.tv_dir"
      @select="onDirPicked"
    />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  NAlert, NButton, NButtonGroup, NCheckbox, NCollapse, NCollapseItem, NEmpty,
  NForm, NFormItem, NIcon, NInput, NInputGroup, NInputNumber,
  NModal, NPopconfirm, NSelect, NSpace, NSpin, NSwitch, NTable, NTag, NTooltip, useMessage
} from 'naive-ui'
import {
  AddOutline, GridOutline, ListOutline, RefreshOutline, SearchOutline
} from '@vicons/ionicons5'
import {
  api, fmtSize,
  type StorageCapacity, type StorageDriverSpec, type StorageFieldSpec, type StorageMount
} from '../api'
import { useViewport } from '../composables/useViewport'
import CloudDirPicker from './CloudDirPicker.vue'
import DriveLogo from './DriveLogo.vue'

const { isMobile } = useViewport()
const router = useRouter()
const message = useMessage()

const loading = ref(true)
const mounts = ref<StorageMount[]>([])
const drivers = ref<StorageDriverSpec[]>([])
const capacities = reactive<Record<string, StorageCapacity>>({})
const viewMode = ref<'grid' | 'table'>('grid')
const driverFilter = ref<string | null>(null)
const searchQuery = ref('')
const busyId = ref<string | null>(null)
const testingId = ref<string | null>(null)
const checkingAll = ref(false)

// Base services (PanSou & TMDB)
const baseCfg = reactive({ pansou_url: '', tmdb_api_key: '' })
const baseMeta = reactive({ tmdb_api_key_set: false })
const savingBase = ref(false)
const testingPansou = ref(false)

// Editor state
const showEditor = ref(false)
const editingId = ref<string | null>(null)
const editingSavedDriver = ref<string>('')
const savedSecrets = ref<Set<string>>(new Set())
const clearedSecrets = ref<Set<string>>(new Set())
const savingMount = ref(false)
const testingDraft = ref(false)
const draftTestMsg = ref('')
const draftTestOk = ref(true)

const draft = reactive({
  name: '',
  driver: 'quark',
  mount_path: '/夸克网盘',
  movie_dir: '/影视/电影',
  tv_dir: '/影视/电视剧',
  is_primary: false,
  disabled: false,
  order: 0,
  cache_expiration: 30,
  order_by: '' as string | null,
  order_direction: '' as string | null,
  extract_folder: '',
  remark: '',
  addition: {} as Record<string, any>
})

const dirPicker = reactive<{ show: boolean; target: 'movie' | 'tv' }>({
  show: false,
  target: 'movie'
})

const driverById = computed(() => new Map(drivers.value.map(d => [d.id, d])))
const activeSpec = computed(() => driverById.value.get(draft.driver))

const driverFilterOptions = computed(() =>
  drivers.value.map(d => ({ label: d.label, value: d.id }))
)

const filteredMounts = computed(() => {
  const q = searchQuery.value.trim().toLowerCase()
  return mounts.value.filter(m => {
    if (driverFilter.value && m.driver !== driverFilter.value) return false
    if (!q) return true
    return [m.name, m.mount_path, m.driver_label, m.remark, m.movie_dir, m.tv_dir]
      .some(s => (s || '').toLowerCase().includes(q))
  })
})

const visibleDriverFields = computed(() => {
  const spec = activeSpec.value
  if (!spec) return []
  return spec.fields.filter(f => {
    if (!f.show_when) return true
    return Object.entries(f.show_when).every(([k, v]) => draft.addition[k] === v)
  })
})

function isSecretSaved(fieldName: string) {
  return Boolean(editingId.value && editingSavedDriver.value === draft.driver && savedSecrets.value.has(fieldName))
}

function fieldPlaceholder(field: StorageFieldSpec) {
  if (field.secret && clearedSecrets.value.has(field.name)) return '保存时将清除此凭据'
  if (field.secret && isSecretSaved(field.name)) return '已保存，留空继续使用原凭据'
  return field.placeholder || ''
}

function toggleClearSecret(fieldName: string, checked: boolean) {
  const next = new Set(clearedSecrets.value)
  if (checked) {
    next.add(fieldName)
    draft.addition[fieldName] = ''
  } else {
    next.delete(fieldName)
  }
  clearedSecrets.value = next
}

function defaultAdditionFor(driverId: string): Record<string, any> {
  const spec = driverById.value.get(driverId)
  const out: Record<string, any> = {}
  if (!spec) return out
  for (const f of spec.fields) {
    out[f.name] = f.secret ? '' : f.default
  }
  return out
}

function uniqueMountPath(basePath: string) {
  const existing = new Set(mounts.value.map(m => m.mount_path.toLowerCase()))
  if (!existing.has(basePath.toLowerCase())) return basePath
  let i = 2
  while (existing.has(`${basePath}${i}`.toLowerCase())) i++
  return `${basePath}${i}`
}

function selectDriver(driverId: string) {
  const spec = driverById.value.get(driverId)
  if (!spec) return
  const prevSpec = activeSpec.value
  draft.driver = driverId
  draft.addition = defaultAdditionFor(driverId)
  clearedSecrets.value = new Set()
  draftTestMsg.value = ''
  if (!editingId.value) {
    if (!draft.name || (prevSpec && draft.name === prevSpec.label)) {
      draft.name = spec.label
    }
    if (!draft.mount_path || (prevSpec && draft.mount_path.startsWith(prevSpec.default_mount))) {
      draft.mount_path = uniqueMountPath(spec.default_mount)
    }
  }
}

function openAdd(driverId?: string) {
  const chosen = driverId || drivers.value[0]?.id || 'quark'
  const spec = driverById.value.get(chosen)
  editingId.value = null
  editingSavedDriver.value = ''
  savedSecrets.value = new Set()
  clearedSecrets.value = new Set()
  draftTestMsg.value = ''
  Object.assign(draft, {
    name: spec?.label || '',
    driver: chosen,
    mount_path: uniqueMountPath(spec?.default_mount || '/新网盘'),
    movie_dir: '/影视/电影',
    tv_dir: '/影视/电视剧',
    is_primary: mounts.value.length === 0,
    disabled: false,
    order: mounts.value.length,
    cache_expiration: 30,
    order_by: '',
    order_direction: '',
    extract_folder: '',
    remark: '',
    addition: defaultAdditionFor(chosen)
  })
  showEditor.value = true
}

function openEdit(m: StorageMount) {
  editingId.value = m.id
  editingSavedDriver.value = m.driver
  savedSecrets.value = new Set(m.secret_fields_set || [])
  clearedSecrets.value = new Set()
  draftTestMsg.value = ''
  const add = { ...defaultAdditionFor(m.driver), ...(m.addition || {}) }
  Object.assign(draft, {
    name: m.name,
    driver: m.driver,
    mount_path: m.mount_path,
    movie_dir: m.movie_dir || '/影视/电影',
    tv_dir: m.tv_dir || '/影视/电视剧',
    is_primary: m.is_primary,
    disabled: m.disabled,
    order: m.order || 0,
    cache_expiration: m.cache_expiration ?? 30,
    order_by: m.order_by || '',
    order_direction: m.order_direction || '',
    extract_folder: m.extract_folder || '',
    remark: m.remark || '',
    addition: add
  })
  showEditor.value = true
}

function openCopy(m: StorageMount) {
  editingId.value = null
  editingSavedDriver.value = ''
  savedSecrets.value = new Set()
  clearedSecrets.value = new Set()
  draftTestMsg.value = ''
  const add = { ...defaultAdditionFor(m.driver), ...(m.addition || {}) }
  Object.assign(draft, {
    name: `${m.name} 副本`,
    driver: m.driver,
    mount_path: uniqueMountPath(m.mount_path),
    movie_dir: m.movie_dir || '/影视/电影',
    tv_dir: m.tv_dir || '/影视/电视剧',
    is_primary: false,
    disabled: false,
    order: mounts.value.length,
    cache_expiration: m.cache_expiration ?? 30,
    order_by: m.order_by || '',
    order_direction: m.order_direction || '',
    extract_folder: m.extract_folder || '',
    remark: m.remark || '',
    addition: add
  })
  showEditor.value = true
  message.info('已复制配置结构，请重新填写网盘认证凭据')
}

function buildAdditionPayload(): Record<string, any> {
  const spec = activeSpec.value
  const payload: Record<string, any> = {}
  if (!spec) return payload
  for (const f of spec.fields) {
    const val = draft.addition[f.name]
    if (f.secret) {
      if (clearedSecrets.value.has(f.name)) {
        payload[f.name] = ''
      } else if (typeof val === 'string' && val.trim()) {
        payload[f.name] = val.trim()
      }
      // When left empty on edit without clearing, omit so backend preserves saved secret
    } else {
      payload[f.name] = val
    }
  }
  return payload
}

function openDirPicker(target: 'movie' | 'tv') {
  dirPicker.target = target
  dirPicker.show = true
}

function onDirPicked(selectedPath: string) {
  if (dirPicker.target === 'movie') draft.movie_dir = selectedPath
  else draft.tv_dir = selectedPath
}

async function testDraft() {
  testingDraft.value = true
  draftTestMsg.value = ''
  try {
    const res = await api.testStorageDraft({
      id: editingId.value || undefined,
      driver: draft.driver,
      addition: buildAdditionPayload()
    })
    const capTxt = res.capacity?.available
      ? ` · 容量 ${fmtSize(res.capacity.used)} / ${fmtSize(res.capacity.total)} (${(res.capacity.percent || 0).toFixed(1)}%)`
      : ''
    draftTestOk.value = true
    draftTestMsg.value = `${res.driver_label} 连接正常 · 根目录 ${res.count} 项${capTxt}`
  } catch (e: any) {
    draftTestOk.value = false
    draftTestMsg.value = e?.message || '连接测试失败'
  } finally {
    testingDraft.value = false
  }
}

async function saveMount() {
  if (!draft.mount_path.trim().startsWith('/')) {
    message.warning('挂载路径须以 / 开头，例如 /夸克网盘')
    return
  }
  savingMount.value = true
  try {
    const body = {
      name: draft.name.trim() || activeSpec.value?.label || draft.driver,
      driver: draft.driver,
      mount_path: draft.mount_path.trim(),
      movie_dir: draft.movie_dir.trim() || '/影视/电影',
      tv_dir: draft.tv_dir.trim() || '/影视/电视剧',
      is_primary: draft.is_primary,
      disabled: draft.disabled,
      order: Number(draft.order) || 0,
      cache_expiration: Number(draft.cache_expiration) || 30,
      order_by: draft.order_by || '',
      order_direction: draft.order_direction || '',
      extract_folder: draft.extract_folder || '',
      remark: draft.remark.trim(),
      addition: buildAdditionPayload()
    }
    const res = editingId.value
      ? await api.updateStorage(editingId.value, body)
      : await api.createStorage(body)
    showEditor.value = false
    message.success(editingId.value ? '已更新网盘挂载' : '已添加网盘挂载')
    await loadAll()
    if (res.item && !res.item.disabled) {
      void testSavedMount(res.item, true)
    }
  } catch (e: any) {
    message.error(e?.message || '保存失败')
  } finally {
    savingMount.value = false
  }
}

async function setPrimary(m: StorageMount) {
  busyId.value = m.id
  try {
    await api.setPrimaryStorage(m.id)
    message.success(`已将「${m.name}」设为主选网盘，仪表盘容量将切换至此盘`)
    await loadAll()
  } catch (e: any) {
    message.error(e?.message || '设置主盘失败')
  } finally {
    busyId.value = null
  }
}

async function toggleMount(m: StorageMount, disabled: boolean) {
  busyId.value = m.id
  try {
    await api.toggleStorage(m.id, disabled)
    message.success(disabled ? `已禁用「${m.name}」` : `已启用「${m.name}」`)
    await loadAll()
  } catch (e: any) {
    message.error(e?.message || '切换状态失败')
  } finally {
    busyId.value = null
  }
}

async function removeMount(m: StorageMount) {
  busyId.value = m.id
  try {
    await api.deleteStorage(m.id)
    delete capacities[m.id]
    message.success(`已删除「${m.name}」`)
    await loadAll()
  } catch (e: any) {
    message.error(e?.message || '删除失败')
  } finally {
    busyId.value = null
  }
}

async function testSavedMount(m: StorageMount, quiet = false) {
  testingId.value = m.id
  try {
    const res = await api.testStorage(m.id)
    if (res.capacity) capacities[m.id] = res.capacity
    m.status = 'work'
    m.status_error = ''
    if (!quiet) {
      const capTxt = res.capacity?.available
        ? `（已用 ${(res.capacity.percent || 0).toFixed(1)}%）`
        : ''
      message.success(`${m.name} 连接正常 · 根目录 ${res.count} 项${capTxt}`)
    }
  } catch (e: any) {
    m.status = 'error'
    m.status_error = e?.message || '连接失败'
    if (!quiet) message.error(`${m.name}：${m.status_error}`)
  } finally {
    testingId.value = null
  }
}

async function checkAllMounts() {
  checkingAll.value = true
  try {
    const targets = mounts.value.filter(m => !m.disabled)
    await Promise.allSettled(targets.map(m => testSavedMount(m, true)))
    message.success(`已检测 ${targets.length} 个已启用网盘`)
  } finally {
    checkingAll.value = false
  }
}

function openInFiles(path: string) {
  router.push({ path: '/files', query: { path } })
}

async function loadCapacities() {
  const enabled = mounts.value.filter(m => !m.disabled && m.supports_capacity)
  await Promise.allSettled(
    enabled.map(async m => {
      try {
        capacities[m.id] = await api.storageCapacity(m.id)
      } catch { /* ignore */ }
    })
  )
}

async function loadAll() {
  loading.value = true
  try {
    const [st, cfg] = await Promise.all([api.storages(), api.settings()])
    mounts.value = st.items || []
    drivers.value = st.drivers || []
    baseCfg.pansou_url = cfg.pansou_url || ''
    baseCfg.tmdb_api_key = ''
    baseMeta.tmdb_api_key_set = Boolean(cfg.tmdb_api_key_set)
  } catch (e: any) {
    message.error(e?.message || '加载存储列表失败')
  } finally {
    loading.value = false
  }
  void loadCapacities()
}

async function saveBaseConfig() {
  savingBase.value = true
  try {
    const payload: Record<string, any> = { pansou_url: baseCfg.pansou_url.trim() }
    if (baseCfg.tmdb_api_key.trim()) payload.tmdb_api_key = baseCfg.tmdb_api_key.trim()
    await api.saveSettings(payload)
    baseCfg.tmdb_api_key = ''
    baseMeta.tmdb_api_key_set = baseMeta.tmdb_api_key_set || Boolean(payload.tmdb_api_key)
    message.success('已保存服务设置')
  } catch (e: any) {
    message.error(e?.message || '保存失败')
  } finally {
    savingBase.value = false
  }
}

async function testPansou() {
  testingPansou.value = true
  try {
    const res = await api.test('pansou', { pansou_url: baseCfg.pansou_url })
    message.success(`PanSou 连接正常（测试命中 ${res.raw_total ?? 0} 条）`)
  } catch (e: any) {
    message.error(`PanSou 测试失败：${e?.message || '未知错误'}`)
  } finally {
    testingPansou.value = false
  }
}

onMounted(loadAll)
</script>

<style scoped>
.ol-conn-page {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.ol-panel {
  border: 1px solid #e4e9f5;
  border-radius: 16px;
  background: #ffffff;
  padding: 18px 20px;
}

.ol-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.ol-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.ol-title {
  margin: 0;
  font-size: 16px;
  font-weight: 700;
  color: #2e263d;
}

.ol-count-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: #ebf0ff;
  color: #1e3a9e;
  font-size: 11.5px;
  font-weight: 600;
}

.ol-sub-badge {
  padding: 2px 8px;
  border-radius: 999px;
  background: #ecfdf3;
  color: #15803d;
  font-size: 11px;
  font-weight: 600;
}

.ol-subtitle {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: #7c788b;
}

.ol-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ol-filter-select {
  width: 132px;
}
.ol-search-input {
  width: 176px;
}
.ol-grid-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}
.ol-grid-3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px 14px;
}

/* Empty Quick-Add */
.ol-empty {
  padding: 18px 8px 10px;
  text-align: center;
}
.ol-empty-title {
  font-size: 15px;
  font-weight: 700;
  color: #2e263d;
}
.ol-empty-desc {
  margin: 6px 0 18px;
  font-size: 13px;
  color: #7c788b;
}
.ol-quick-drivers {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  text-align: left;
}
.ol-quick-driver {
  border: 1px solid #e4e9f5;
  background: #f8faff;
  border-radius: 14px;
  padding: 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  cursor: pointer;
  font: inherit;
  color: inherit;
  transition: border-color 0.16s ease, background 0.16s ease, transform 0.16s ease;
}
.ol-quick-driver:hover {
  border-color: #3b63f6;
  background: #f4f7ff;
  transform: translateY(-2px);
}
.ol-quick-copy {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.ol-quick-copy strong {
  font-size: 14px;
  color: #2e263d;
}
.ol-quick-copy small {
  font-size: 11.5px;
  color: #7c788b;
  line-height: 1.35;
}
.ol-quick-cta {
  font-size: 12px;
  font-weight: 600;
  color: #3b63f6;
  flex-shrink: 0;
}

/* OpenList Card Grid */
.ol-card-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(100%, 330px), 1fr));
  gap: 14px;
}

.ol-mount-card {
  border: 1px solid #e4e9f5;
  border-radius: 14px;
  padding: 14px 16px;
  background: #f8faff;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color 0.16s ease, box-shadow 0.16s ease;
}
.ol-mount-card:hover {
  border-color: #93aafd;
  box-shadow: 0 4px 16px rgba(59, 99, 246, 0.1);
}
.ol-mount-card.is-primary {
  border-color: #93aafd;
  background: linear-gradient(180deg, #f4f7ff 0%, #ffffff 100%);
}
.ol-mount-card.is-disabled {
  opacity: 0.66;
}

.ol-card-top {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}
.ol-card-ident {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.ol-card-titles {
  min-width: 0;
}
.ol-card-name-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.ol-card-name {
  font-size: 14.5px;
  font-weight: 700;
  color: #2e263d;
}
.ol-mount-path {
  border: 0;
  background: transparent;
  padding: 0;
  margin-top: 2px;
  color: #2546d4;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  cursor: pointer;
  text-align: left;
}
.ol-mount-path:hover:not(:disabled) {
  text-decoration: underline;
}
.ol-mount-path:disabled {
  color: #9ca3af;
  cursor: default;
}

.ol-card-badges {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}
.ol-driver-tag {
  background: #eef5fb;
  color: #475569;
}

.ol-cap-box {
  background: #ffffff;
  border: 1px solid #e4e9f5;
  border-radius: 10px;
  padding: 8px 10px;
}
.ol-cap-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  color: #64748b;
  margin-bottom: 5px;
}
.ol-cap-meta strong {
  color: #1e3a9e;
}
.ol-cap-track {
  height: 6px;
  border-radius: 999px;
  background: #ebf0ff;
  overflow: hidden;
}
.ol-cap-fill {
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, #6082fa 0%, #2546d4 100%);
}

.ol-error-banner {
  padding: 6px 10px;
  border-radius: 8px;
  background: #fef2f2;
  color: #b91c1c;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ol-media-dirs {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.ol-dir-pill {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  border-radius: 8px;
  background: #f2f5fc;
  font-size: 11.5px;
  min-width: 0;
}
.ol-dir-tag {
  padding: 1px 5px;
  border-radius: 4px;
  background: #ebf0ff;
  color: #1e3a9e;
  font-weight: 600;
  flex-shrink: 0;
}
.ol-dir-pill code {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #3f3a4f;
}

.ol-remark {
  margin: 0;
  font-size: 12px;
  color: #8a8d93;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ol-card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 8px;
  border-top: 1px solid #e8edf7;
}
.ol-card-left-acts {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ol-order-meta {
  font-size: 11.5px;
  color: #9ca3af;
}
.ol-card-right-acts {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-wrap: wrap;
}

/* Table View */
.ol-table-wrap {
  overflow-x: auto;
}
.ol-tbl-mount {
  display: flex;
  align-items: center;
  gap: 10px;
}
.ol-tbl-title {
  display: flex;
  align-items: center;
  gap: 6px;
}
.ol-tbl-sub {
  font-size: 11.5px;
  color: #8a8d93;
}
.ol-tbl-dirs {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: #4b465c;
}
.row-disabled {
  opacity: 0.6;
}

/* Base Services */
.ol-services-header {
  margin-bottom: 14px;
}
.ol-services-title {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  color: #2e263d;
}
.ol-services-actions {
  display: flex;
  gap: 8px;
  padding-left: 130px;
}

/* Add / Edit Modal */
.ol-editor-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-height: 70vh;
  overflow-y: auto;
  padding-right: 4px;
}
.ol-form-sec {
  padding: 14px 16px;
  border-radius: 12px;
  background: #f8faff;
  border: 1px solid #e4e9f5;
}
.ol-media-sec {
  background: #f4f7ff;
  border-color: #ccd9ff;
}
.ol-sec-label {
  font-size: 13px;
  font-weight: 700;
  color: #1e3496;
  margin-bottom: 10px;
}
.ol-driver-cards {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 8px;
}
.ol-driver-option {
  border: 1.5px solid #dfe6f4;
  border-radius: 11px;
  background: #ffffff;
  padding: 10px 11px;
  display: flex;
  align-items: center;
  gap: 9px;
  cursor: pointer;
  text-align: left;
  font: inherit;
  color: inherit;
  transition: border-color 0.14s ease, background 0.14s ease;
}
.ol-driver-option:hover {
  border-color: #93aafd;
}
.ol-driver-option.active {
  border-color: #3b63f6;
  background: #ebf0ff;
}
.ol-driver-opt-text {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.ol-driver-opt-text strong {
  font-size: 13.5px;
  color: #2e263d;
}
.ol-driver-opt-text small {
  font-size: 11px;
  color: #7c788b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ol-dyn-fields {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ol-field-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 3px;
}
.ol-field-help {
  font-size: 11.5px;
  color: #7c788b;
  margin-top: 3px;
  line-height: 1.4;
}
.ol-switch-hint {
  margin-left: 8px;
  font-size: 11.5px;
  color: #7c788b;
}
.ol-editor-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.ol-editor-footer-right {
  display: flex;
  gap: 8px;
}

@media (max-width: 768px) {
  .ol-panel {
    padding: 14px;
    border-radius: 14px;
  }
  .ol-header-actions {
    width: 100%;
  }
  .ol-filter-select,
  .ol-search-input {
    flex: 1 1 130px;
    width: auto;
    min-width: 0;
  }
  .ol-card-footer {
    flex-wrap: wrap;
  }
  .ol-quick-drivers,
  .ol-driver-cards,
  .ol-grid-2,
  .ol-grid-3 {
    grid-template-columns: 1fr;
  }
  .ol-services-actions {
    padding-left: 0;
  }
  .ol-editor-footer {
    flex-wrap: wrap;
  }
}

@media (max-width: 520px) {
  .ol-media-dirs {
    grid-template-columns: 1fr;
  }
}
</style>
