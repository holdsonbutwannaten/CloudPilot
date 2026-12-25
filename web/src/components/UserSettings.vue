<template>
  <div class="users-panel">
    <!-- Top Row: Profile & Change Password -->
    <div class="users-top-grid">
      <!-- My Account Card -->
      <section class="cp-panel">
        <div class="cp-panel-head">
          <div class="cp-profile-ident">
            <div class="cp-avatar-badge" :class="{ isAdmin: me?.super_user }">
              {{ initialOf(me?.display_name || me?.username || 'U') }}
            </div>
            <div class="cp-profile-copy">
              <div class="cp-profile-name-row">
                <h3 class="cp-panel-title">{{ me?.display_name || me?.username || '加载中...' }}</h3>
                <span v-if="me" class="cp-role-pill" :class="me.role === 'admin' ? 'is-admin' : 'is-user'">
                  {{ me.role === 'admin' ? '管理员' : '普通用户' }}
                </span>
              </div>
              <p class="cp-panel-sub">
                <span>@{{ me?.username || '-' }}</span>
                <span class="cp-dot">·</span>
                <span>最近登录：{{ fmtTime(me?.last_login) }}</span>
              </p>
            </div>
          </div>
        </div>

        <n-form label-placement="top" class="cp-form" @submit.prevent="saveProfile">
          <div class="cp-form-row">
            <n-form-item label="登录用户名">
              <n-input v-model:value="profileForm.username" placeholder="2-32 位字母/数字/下划线" />
            </n-form-item>
            <n-form-item label="显示名称">
              <n-input v-model:value="profileForm.display_name" placeholder="例如：管理员 / 小明" />
            </n-form-item>
          </div>
          <div class="cp-form-actions">
            <n-button type="primary" :loading="savingProfile" @click="saveProfile">保存资料</n-button>
          </div>
        </n-form>
      </section>

      <!-- Change My Password Card -->
      <section class="cp-panel">
        <div class="cp-panel-head">
          <div>
            <h3 class="cp-panel-title">修改登录密码</h3>
            <p class="cp-panel-sub">修改密码后，其他设备的旧登录会话将自动失效。</p>
          </div>
        </div>

        <n-form label-placement="top" class="cp-form" @submit.prevent="submitPassword">
          <n-form-item label="当前密码">
            <n-input
              v-model:value="pwForm.current"
              type="password"
              show-password-on="click"
              placeholder="请输入当前密码"
              autocomplete="current-password"
            />
          </n-form-item>
          <div class="cp-form-row">
            <n-form-item label="新密码">
              <n-input
                v-model:value="pwForm.next"
                type="password"
                show-password-on="click"
                placeholder="至少 6 位字符"
                autocomplete="new-password"
              />
            </n-form-item>
            <n-form-item label="确认新密码">
              <n-input
                v-model:value="pwForm.confirm"
                type="password"
                show-password-on="click"
                placeholder="再次输入新密码"
                autocomplete="new-password"
                @keyup.enter="submitPassword"
              />
            </n-form-item>
          </div>
          <div class="cp-form-actions">
            <n-button type="primary" :loading="savingPw" @click="submitPassword">更新密码</n-button>
          </div>
        </n-form>
      </section>
    </div>

    <!-- Admin Section: User Management List -->
    <section v-if="me?.super_user" class="cp-panel">
      <div class="cp-panel-head cp-head-between">
        <div>
          <div class="cp-title-row">
            <h3 class="cp-panel-title">用户列表</h3>
            <span class="cp-count-pill">共 {{ users.length }} 位用户</span>
          </div>
          <p class="cp-panel-sub">管理员可新增账号、分配角色、启停账号、重置密码或强制下线设备；普通用户仅可浏览、搜索与订阅。</p>
        </div>
        <div class="cp-head-actions">
          <n-button size="small" secondary :loading="loadingUsers" @click="loadUsers">刷新</n-button>
          <n-button size="small" type="primary" @click="openCreateModal">新建用户</n-button>
        </div>
      </div>

      <div v-if="loadingUsers && !users.length" class="cp-empty">正在加载用户列表...</div>
      <div v-else-if="!isMobile" class="cp-table-wrap">
        <table class="cp-table">
          <thead>
            <tr>
              <th>用户</th>
              <th>角色</th>
              <th>状态</th>
              <th>最近登录</th>
              <th>创建时间</th>
              <th class="col-actions">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="u in users" :key="u.id" :class="{ 'is-disabled': !u.enabled }">
              <td>
                <div class="cp-user-cell">
                  <div class="cp-user-avatar" :class="{ isAdmin: u.role === 'admin' }">
                    {{ initialOf(u.display_name || u.username) }}
                  </div>
                  <div class="cp-user-meta">
                    <div class="cp-user-name">
                      <span>{{ u.display_name || u.username }}</span>
                      <span v-if="u.id === me?.id" class="cp-self-tag">当前</span>
                    </div>
                    <div class="cp-user-handle">@{{ u.username }}</div>
                  </div>
                </div>
              </td>
              <td>
                <span class="cp-role-pill" :class="u.role === 'admin' ? 'is-admin' : 'is-user'">
                  {{ u.role === 'admin' ? '管理员' : '普通用户' }}
                </span>
              </td>
              <td>
                <div class="cp-status-cell">
                  <n-switch
                    size="small"
                    :value="u.enabled"
                    :disabled="isProtectedAdmin(u) || u.id === me?.id || busyUserId === u.id"
                    @update:value="(val: boolean) => toggleEnabled(u, val)"
                  />
                  <span class="cp-status-text" :class="u.enabled ? 'is-on' : 'is-off'">
                    {{ u.enabled ? '已启用' : '已禁用' }}
                  </span>
                </div>
              </td>
              <td class="cp-time-cell">{{ fmtTime(u.last_login) }}</td>
              <td class="cp-time-cell">{{ fmtTime(u.created) }}</td>
              <td class="col-actions">
                <div class="cp-row-actions">
                  <n-button size="tiny" quaternary type="primary" @click="openEditModal(u)">编辑</n-button>
                  <n-button size="tiny" quaternary type="primary" @click="openResetModal(u)">重置密码</n-button>
                  <n-popconfirm
                    positive-text="确认下线"
                    negative-text="取消"
                    @positive-click="revokeSessions(u)"
                  >
                    <template #trigger>
                      <n-button size="tiny" quaternary :loading="busyUserId === u.id">强制下线</n-button>
                    </template>
                    确认让 {{ u.display_name || u.username }}（@{{ u.username }}）的所有登录会话立即失效？
                  </n-popconfirm>
                  <n-popconfirm
                    v-if="u.id !== me?.id && !isProtectedAdmin(u)"
                    positive-text="确认删除"
                    negative-text="取消"
                    @positive-click="removeUser(u)"
                  >
                    <template #trigger>
                      <n-button size="tiny" quaternary type="error" :loading="busyUserId === u.id">删除</n-button>
                    </template>
                    确认永久删除用户 @{{ u.username }}？该操作不可恢复。
                  </n-popconfirm>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- Mobile User Cards -->
      <div v-else class="cp-user-mobile-list">
        <article v-for="u in users" :key="u.id" class="cp-user-mobile-card" :class="{ 'is-disabled': !u.enabled }">
          <div class="cp-user-mobile-top">
            <div class="cp-user-cell">
              <div class="cp-user-avatar" :class="{ isAdmin: u.role === 'admin' }">
                {{ initialOf(u.display_name || u.username) }}
              </div>
              <div class="cp-user-meta">
                <div class="cp-user-name">
                  <span>{{ u.display_name || u.username }}</span>
                  <span v-if="u.id === me?.id" class="cp-self-tag">当前</span>
                </div>
                <div class="cp-user-handle">@{{ u.username }}</div>
              </div>
            </div>
            <span class="cp-role-pill" :class="u.role === 'admin' ? 'is-admin' : 'is-user'">
              {{ u.role === 'admin' ? '管理员' : '普通用户' }}
            </span>
          </div>

          <div class="cp-user-mobile-meta">
            <div class="cp-status-cell">
              <n-switch
                size="small"
                :value="u.enabled"
                :disabled="isProtectedAdmin(u) || u.id === me?.id || busyUserId === u.id"
                @update:value="(val: boolean) => toggleEnabled(u, val)"
              />
              <span class="cp-status-text" :class="u.enabled ? 'is-on' : 'is-off'">
                {{ u.enabled ? '已启用' : '已禁用' }}
              </span>
            </div>
            <span class="cp-time-cell">最近登录：{{ fmtTime(u.last_login) }}</span>
          </div>

          <div class="cp-user-mobile-actions">
            <n-button size="small" quaternary type="primary" @click="openEditModal(u)">编辑</n-button>
            <n-button size="small" quaternary type="primary" @click="openResetModal(u)">重置密码</n-button>
            <n-popconfirm
              positive-text="确认下线"
              negative-text="取消"
              @positive-click="revokeSessions(u)"
            >
              <template #trigger>
                <n-button size="small" quaternary :loading="busyUserId === u.id">强制下线</n-button>
              </template>
              确认让 {{ u.display_name || u.username }}（@{{ u.username }}）的所有登录会话立即失效？
            </n-popconfirm>
            <n-popconfirm
              v-if="u.id !== me?.id && !isProtectedAdmin(u)"
              positive-text="确认删除"
              negative-text="取消"
              @positive-click="removeUser(u)"
            >
              <template #trigger>
                <n-button size="small" quaternary type="error" :loading="busyUserId === u.id">删除</n-button>
              </template>
              确认永久删除用户 @{{ u.username }}？该操作不可恢复。
            </n-popconfirm>
          </div>
        </article>
      </div>
    </section>

    <!-- Create / Edit User Modal -->
    <n-modal
      v-model:show="editorOpen"
      preset="card"
      :title="editingUser ? `编辑用户 · @${editingUser.username}` : '新建用户'"
      style="width: 460px; max-width: 94vw"
      :bordered="false"
    >
      <n-form label-placement="top" @submit.prevent="saveEditor">
        <n-form-item label="用户名" required>
          <n-input v-model:value="editorForm.username" placeholder="2-32 位字母/数字/下划线/点/短横线" />
        </n-form-item>
        <n-form-item label="显示名称">
          <n-input v-model:value="editorForm.display_name" placeholder="选填，例如：家人账号" />
        </n-form-item>
        <n-form-item v-if="!editingUser" label="初始密码" required>
          <n-input
            v-model:value="editorForm.password"
            type="password"
            show-password-on="click"
            placeholder="至少 6 位字符"
            autocomplete="new-password"
          />
        </n-form-item>
        <n-form-item label="角色权限">
          <n-select v-model:value="editorForm.role" :options="roleOptions" :disabled="Boolean(editingUser && isProtectedAdmin(editingUser))" />
        </n-form-item>
        <n-form-item label="账号状态">
          <div class="cp-modal-switch-row">
            <n-switch
              v-model:value="editorForm.enabled"
              :disabled="Boolean(editingUser && (editingUser.id === me?.id || isProtectedAdmin(editingUser)))"
            />
            <span class="cp-panel-sub">{{ editorForm.enabled ? '允许登录使用' : '禁用后无法登录且旧会话立即失效' }}</span>
          </div>
        </n-form-item>
        <div class="cp-modal-footer">
          <n-button @click="editorOpen = false">取消</n-button>
          <n-button type="primary" :loading="savingEditor" @click="saveEditor">
            {{ editingUser ? '保存修改' : '创建用户' }}
          </n-button>
        </div>
      </n-form>
    </n-modal>

    <!-- Reset Password Modal -->
    <n-modal
      v-model:show="resetOpen"
      preset="card"
      :title="`重置密码 · @${resetTarget?.username || ''}`"
      style="width: 420px; max-width: 94vw"
      :bordered="false"
    >
      <n-form label-placement="top" @submit.prevent="submitReset">
        <p class="cp-reset-hint">
          重置后，<strong>{{ resetTarget?.display_name || resetTarget?.username }}</strong>
          在所有设备上的旧登录令牌将立即失效。
        </p>
        <n-form-item label="新密码" required>
          <n-input
            v-model:value="resetForm.next"
            type="password"
            show-password-on="click"
            placeholder="至少 6 位字符"
            autocomplete="new-password"
          />
        </n-form-item>
        <n-form-item label="确认新密码" required>
          <n-input
            v-model:value="resetForm.confirm"
            type="password"
            show-password-on="click"
            placeholder="再次输入新密码"
            autocomplete="new-password"
            @keyup.enter="submitReset"
          />
        </n-form-item>
        <div class="cp-modal-footer">
          <n-button @click="resetOpen = false">取消</n-button>
          <n-button type="primary" :loading="savingReset" @click="submitReset">确认重置</n-button>
        </div>
      </n-form>
    </n-modal>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import {
  NButton, NForm, NFormItem, NInput, NModal, NPopconfirm, NSelect, NSwitch, useMessage
} from 'naive-ui'
import {
  api, clearToken, setToken,
  type UserAccount, type UserRole
} from '../api'
import { useViewport } from '../composables/useViewport'

const { isMobile } = useViewport()
const message = useMessage()
const router = useRouter()

const me = ref<UserAccount | null>(null)
const users = ref<UserAccount[]>([])
const loadingUsers = ref(false)
const busyUserId = ref<number | null>(null)

const profileForm = reactive({ username: '', display_name: '' })
const savingProfile = ref(false)

const pwForm = reactive({ current: '', next: '', confirm: '' })
const savingPw = ref(false)

const editorOpen = ref(false)
const editingUser = ref<UserAccount | null>(null)
const savingEditor = ref(false)
const editorForm = reactive<{
  username: string
  display_name: string
  password: string
  role: UserRole
  enabled: boolean
}>({
  username: '',
  display_name: '',
  password: '',
  role: 'user',
  enabled: true
})

const resetOpen = ref(false)
const resetTarget = ref<UserAccount | null>(null)
const savingReset = ref(false)
const resetForm = reactive({ next: '', confirm: '' })

const roleOptions = [
  { label: '普通用户（浏览 / 搜索 / 订阅 / 改自己密码）', value: 'user' },
  { label: '管理员（完整系统设置与用户管理权限）', value: 'admin' }
]

const enabledAdminCount = computed(() =>
  users.value.filter((u) => u.role === 'admin' && u.enabled).length
)

function isProtectedAdmin(u: UserAccount): boolean {
  return u.role === 'admin' && u.enabled && enabledAdminCount.value <= 1
}

function initialOf(name: string): string {
  const clean = (name || 'U').trim()
  return clean ? clean[0].toUpperCase() : 'U'
}

function fmtTime(ts?: number): string {
  if (!ts || ts <= 0) return '从未登录'
  const d = new Date(ts * 1000)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function notifyUserChanged() {
  window.dispatchEvent(new CustomEvent('cp:user-updated'))
}

async function loadMe() {
  try {
    const info = await api.me()
    me.value = info
    profileForm.username = info.username || ''
    profileForm.display_name = info.display_name || ''
  } catch (e: any) {
    message.error(e.message || '加载账号信息失败')
  }
}

async function loadUsers() {
  if (!me.value?.super_user) return
  loadingUsers.value = true
  try {
    const res = await api.users()
    users.value = res.items || []
  } catch (e: any) {
    message.error(e.message || '加载用户列表失败')
  } finally {
    loadingUsers.value = false
  }
}

async function saveProfile() {
  const username = profileForm.username.trim()
  const display_name = profileForm.display_name.trim()
  if (!username) {
    message.warning('请输入登录用户名')
    return
  }
  savingProfile.value = true
  try {
    const res = await api.updateProfile({ username, display_name })
    if (res.access_token) setToken(res.access_token)
    await loadMe()
    await loadUsers()
    notifyUserChanged()
    message.success('个人资料已更新')
  } catch (e: any) {
    message.error(e.message || '保存失败')
  } finally {
    savingProfile.value = false
  }
}

async function submitPassword() {
  if (!pwForm.current) {
    message.warning('请输入当前密码')
    return
  }
  if (pwForm.next.length < 6) {
    message.warning('新密码至少需要 6 个字符')
    return
  }
  if (pwForm.next !== pwForm.confirm) {
    message.warning('两次输入的新密码不一致')
    return
  }
  savingPw.value = true
  try {
    const res = await api.changePassword(pwForm.current, pwForm.next)
    if (res.access_token) setToken(res.access_token)
    pwForm.current = ''
    pwForm.next = ''
    pwForm.confirm = ''
    message.success('密码已更新，其他设备会话已自动失效')
  } catch (e: any) {
    message.error(e.message || '修改密码失败')
  } finally {
    savingPw.value = false
  }
}

function openCreateModal() {
  editingUser.value = null
  editorForm.username = ''
  editorForm.display_name = ''
  editorForm.password = ''
  editorForm.role = 'user'
  editorForm.enabled = true
  editorOpen.value = true
}

function openEditModal(u: UserAccount) {
  editingUser.value = u
  editorForm.username = u.username
  editorForm.display_name = u.display_name || ''
  editorForm.password = ''
  editorForm.role = u.role
  editorForm.enabled = u.enabled
  editorOpen.value = true
}

async function saveEditor() {
  const username = editorForm.username.trim()
  const display_name = editorForm.display_name.trim()
  if (!username) {
    message.warning('请输入用户名')
    return
  }
  if (!editingUser.value && editorForm.password.length < 6) {
    message.warning('初始密码至少需要 6 个字符')
    return
  }
  savingEditor.value = true
  try {
    if (editingUser.value) {
      const res = await api.updateUser(editingUser.value.id, {
        username,
        display_name,
        role: editorForm.role,
        enabled: editorForm.enabled
      })
      if (res.access_token) setToken(res.access_token)
      message.success('用户信息已更新')
    } else {
      await api.createUser({
        username,
        password: editorForm.password,
        display_name,
        role: editorForm.role,
        enabled: editorForm.enabled
      })
      message.success(`已创建用户 @${username}`)
    }
    editorOpen.value = false
    await loadMe()
    await loadUsers()
    notifyUserChanged()
  } catch (e: any) {
    message.error(e.message || '保存失败')
  } finally {
    savingEditor.value = false
  }
}

async function toggleEnabled(u: UserAccount, enabled: boolean) {
  busyUserId.value = u.id
  try {
    await api.updateUser(u.id, { enabled })
    u.enabled = enabled
    message.success(enabled ? `已启用 @${u.username}` : `已禁用 @${u.username}`)
  } catch (e: any) {
    message.error(e.message || '状态更新失败')
  } finally {
    busyUserId.value = null
  }
}

function openResetModal(u: UserAccount) {
  resetTarget.value = u
  resetForm.next = ''
  resetForm.confirm = ''
  resetOpen.value = true
}

async function submitReset() {
  if (!resetTarget.value) return
  if (resetForm.next.length < 6) {
    message.warning('新密码至少需要 6 个字符')
    return
  }
  if (resetForm.next !== resetForm.confirm) {
    message.warning('两次输入的新密码不一致')
    return
  }
  savingReset.value = true
  try {
    const res = await api.resetUserPassword(resetTarget.value.id, resetForm.next)
    if (res.access_token) setToken(res.access_token)
    resetOpen.value = false
    message.success(`已重置 @${resetTarget.value.username} 的密码`)
  } catch (e: any) {
    message.error(e.message || '重置密码失败')
  } finally {
    savingReset.value = false
  }
}

async function revokeSessions(u: UserAccount) {
  busyUserId.value = u.id
  try {
    const res = await api.revokeUserSessions(u.id)
    if (res.self_revoked) {
      clearToken()
      message.info('当前账号所有会话已下线，请重新登录')
      router.replace('/login')
      return
    }
    message.success(`已强制下线 @${u.username} 的所有会话`)
  } catch (e: any) {
    message.error(e.message || '操作失败')
  } finally {
    busyUserId.value = null
  }
}

async function removeUser(u: UserAccount) {
  busyUserId.value = u.id
  try {
    await api.deleteUser(u.id)
    users.value = users.value.filter((x) => x.id !== u.id)
    message.success(`已删除用户 @${u.username}`)
  } catch (e: any) {
    message.error(e.message || '删除失败')
  } finally {
    busyUserId.value = null
  }
}

onMounted(async () => {
  await loadMe()
  await loadUsers()
})
</script>

<style scoped>
.users-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.users-top-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.cp-panel {
  background: #ffffff;
  border: 1px solid #e4e9f5;
  border-radius: 14px;
  padding: 18px 20px;
}

.cp-panel-head {
  margin-bottom: 14px;
}

.cp-head-between {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.cp-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cp-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cp-panel-title {
  margin: 0;
  font-size: 15.5px;
  font-weight: 700;
  color: #1e293b;
}

.cp-panel-sub {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: #64748b;
  line-height: 1.45;
}

.cp-profile-ident {
  display: flex;
  align-items: center;
  gap: 12px;
}

.cp-avatar-badge {
  width: 44px;
  height: 44px;
  border-radius: 13px;
  display: grid;
  place-items: center;
  font-size: 18px;
  font-weight: 800;
  background: #f1f5f9;
  color: #475569;
  flex-shrink: 0;
}

.cp-avatar-badge.isAdmin {
  background: linear-gradient(135deg, #6082fa 0%, #3b63f6 100%);
  color: #ffffff;
}

.cp-profile-copy {
  min-width: 0;
}

.cp-profile-name-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cp-dot {
  margin: 0 5px;
}

.cp-role-pill {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}

.cp-role-pill.is-admin {
  background: #ebf0ff;
  color: #2546d4;
}

.cp-role-pill.is-user {
  background: #f1f5f9;
  color: #475569;
}

.cp-count-pill {
  padding: 2px 9px;
  border-radius: 999px;
  background: #ebf0ff;
  color: #2546d4;
  font-size: 11.5px;
  font-weight: 600;
}

.cp-form-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}

.cp-form-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: 2px;
}

.cp-table-wrap {
  overflow-x: auto;
}

.cp-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.cp-table th {
  text-align: left;
  padding: 10px 12px;
  font-size: 12px;
  font-weight: 600;
  color: #64748b;
  background: #f8faff;
  border-bottom: 1px solid #e4e9f5;
  white-space: nowrap;
}

.cp-table td {
  padding: 12px;
  border-bottom: 1px solid #eef2fa;
  vertical-align: middle;
}

.cp-table tbody tr:last-child td {
  border-bottom: 0;
}

.cp-table tbody tr:hover {
  background: #f9fbff;
}

.cp-table tbody tr.is-disabled {
  opacity: 0.65;
}

.cp-table .col-actions {
  text-align: right;
  white-space: nowrap;
}

.cp-user-cell {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 160px;
}

.cp-user-avatar {
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  font-size: 13.5px;
  font-weight: 700;
  background: #f1f5f9;
  color: #475569;
  flex-shrink: 0;
}

.cp-user-avatar.isAdmin {
  background: #ebf0ff;
  color: #2546d4;
}

.cp-user-meta {
  min-width: 0;
}

.cp-user-name {
  display: flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  color: #1e293b;
}

.cp-self-tag {
  padding: 1px 6px;
  border-radius: 999px;
  background: #dbe5ff;
  color: #1e3a9e;
  font-size: 10.5px;
  font-weight: 700;
}

.cp-user-handle {
  font-size: 12px;
  color: #64748b;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
}

.cp-status-cell {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}

.cp-status-text {
  font-size: 12px;
  font-weight: 500;
}

.cp-status-text.is-on {
  color: #15803d;
}

.cp-status-text.is-off {
  color: #94a3b8;
}

.cp-time-cell {
  font-size: 12px;
  color: #64748b;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.cp-row-actions {
  display: inline-flex;
  align-items: center;
  justify-content: flex-end;
  gap: 2px;
}

.cp-empty {
  padding: 24px 0;
  text-align: center;
  color: #64748b;
  font-size: 13px;
}

.cp-modal-switch-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.cp-modal-footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 6px;
}

.cp-reset-hint {
  margin: 0 0 14px;
  font-size: 13px;
  color: #475569;
  line-height: 1.5;
}

@media (max-width: 960px) {
  .users-top-grid,
  .cp-form-row {
    grid-template-columns: minmax(0, 1fr);
  }
}

.cp-user-mobile-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.cp-user-mobile-card {
  border: 1px solid #e4e9f5;
  border-radius: 12px;
  background: #f8faff;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cp-user-mobile-card.is-disabled {
  opacity: 0.66;
}
.cp-user-mobile-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.cp-user-mobile-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.cp-user-mobile-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 4px;
  padding-top: 8px;
  border-top: 1px solid #e8edf7;
}

@media (max-width: 768px) {
  .cp-panel {
    padding: 14px;
  }
  .cp-user-cell {
    min-width: 0;
  }
}
</style>
