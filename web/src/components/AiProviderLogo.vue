<template>
  <span
    class="ai-provider-logo"
    :class="{ 'is-compact': size <= 20, 'is-fallback': !logoSrc }"
    :style="boxStyle"
  >
    <img
      v-if="logoSrc"
      :src="logoSrc"
      :alt="alt"
      class="ai-provider-logo-img"
      draggable="false"
      @error="imgFailed = true"
    />
    <n-icon v-else :component="SparklesOutline" :size="fallbackIconSize" aria-hidden="true" />
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { NIcon } from 'naive-ui'
import { SparklesOutline } from '@vicons/ionicons5'

const PROVIDER_LOGO_MAP: Record<string, string> = {
  openai: '/providers/openai.svg',
  openai_responses: '/providers/openai.svg',
  claude: '/providers/claude.svg',
  gemini: '/providers/gemini.svg',
  grok: '/providers/grok.svg',
  mistral: '/providers/mistral.svg',
  deepseek: '/providers/deepseek.svg',
  qwen: '/providers/qwen.svg',
  doubao: '/providers/doubao.svg',
  kimi: '/providers/kimi.svg',
  glm: '/providers/glm.svg',
  minimax: '/providers/minimax.svg',
  hunyuan: '/providers/hunyuan.svg',
  qianfan: '/providers/qianfan.svg',
  stepfun: '/providers/stepfun.svg',
  mimo: '/providers/mimo.svg',
  openrouter: '/providers/openrouter.svg',
  siliconflow: '/providers/siliconflow.svg',
  ollama: '/providers/ollama.svg',
  lmstudio: '/providers/lmstudio.svg'
}

const props = withDefaults(defineProps<{
  provider?: string
  size?: number
  radius?: number
  alt?: string
}>(), {
  provider: '',
  size: 28,
  alt: ''
})

const imgFailed = ref(false)

watch(() => props.provider, () => {
  imgFailed.value = false
})

const normalizedProvider = computed(() => (props.provider || '').trim().toLowerCase())

const logoSrc = computed(() => {
  if (imgFailed.value) return ''
  return PROVIDER_LOGO_MAP[normalizedProvider.value] || ''
})

const computedRadius = computed(() => {
  if (typeof props.radius === 'number') return props.radius
  return Math.max(4, Math.round(props.size * 0.28))
})

const fallbackIconSize = computed(() => Math.max(11, Math.round(props.size * 0.56)))

const boxStyle = computed(() => ({
  width: `${props.size}px`,
  height: `${props.size}px`,
  borderRadius: `${computedRadius.value}px`
}))
</script>

<style scoped>
.ai-provider-logo {
  display: inline-grid;
  flex: 0 0 auto;
  place-items: center;
  overflow: hidden;
  background: #ffffff;
  box-shadow: inset 0 0 0 1px rgba(48, 35, 67, 0.09), 0 1px 2px rgba(48, 35, 67, 0.05);
  user-select: none;
  vertical-align: middle;
}

.ai-provider-logo.is-compact {
  box-shadow: inset 0 0 0 1px rgba(48, 35, 67, 0.09);
}

.ai-provider-logo-img {
  width: 72%;
  height: 72%;
  display: block;
  object-fit: contain;
}

.ai-provider-logo.is-compact .ai-provider-logo-img {
  width: 76%;
  height: 76%;
}

.ai-provider-logo.is-fallback {
  background: #ebf0ff;
  color: #1e3a9e;
  box-shadow: none;
}
</style>
