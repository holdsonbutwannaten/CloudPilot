<template>
  <div class="login-wrap">
    <n-card class="login-card" :bordered="false">
      <div class="head">
        <img :src="brandLogo" alt="CloudPilot" class="logo" />
        <h1>CloudPilot</h1>
        <p>网盘媒体中心 · 搜索 / 转存 / 整理</p>
      </div>
      <n-form @submit.prevent="submit">
        <n-form-item label="用户名">
          <n-input v-model:value="username" placeholder="admin" />
        </n-form-item>
        <n-form-item label="密码">
          <n-input v-model:value="password" type="password" show-password-on="click"
                   placeholder="请输入密码" @keyup.enter="submit" />
        </n-form-item>
        <n-button type="primary" block :loading="loading" @click="submit">登录</n-button>
      </n-form>
    </n-card>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue'
import { NCard, NForm, NFormItem, NInput, NButton, useMessage } from 'naive-ui'
import { api, setToken } from '../api'
import { useRouter } from 'vue-router'
import brandLogo from '../assets/cloudpilot-logo.svg'

const username = ref('admin')
const password = ref('')
const loading = ref(false)
const message = useMessage()
const router = useRouter()

async function submit() {
  if (loading.value) return
  loading.value = true
  try {
    const d = await api.login(username.value, password.value)
    setToken(d.access_token)
    router.push('/dashboard')
  } catch (e: any) {
    message.error(e.message || '登录失败')
  } finally {
    loading.value = false
  }
}
</script>

<style scoped>
.login-wrap { min-height: 100vh; min-height: 100dvh; padding: 16px; display: grid; place-items: center;
  background: radial-gradient(1200px 600px at 50% -10%, #dce5ff 0%, #f4f6fc 60%); }
.login-card { width: 100%; max-width: 380px; background: #ffffff; border-radius: 16px; box-shadow: 0 12px 40px rgba(15, 23, 42, .08); }
.head { text-align: center; margin-bottom: 18px; }
.logo { width: 56px; height: 56px; margin: 0 auto 10px; display: block; object-fit: contain; }
.head h1 { margin: 0; font-size: 20px; color: #1e293b; }
.head p { margin: 6px 0 0; color: #8a8d93; font-size: 13px; }
</style>
