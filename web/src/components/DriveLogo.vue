<template>
  <span
    class="drive-logo"
    :class="{ 'is-compact': size <= 18, 'is-fallback': !logoSrc }"
    :data-tone="tone || 'violet'"
    :style="boxStyle"
  >
    <img
      v-if="logoSrc"
      :src="logoSrc"
      :alt="alt || driver || '网盘'"
      class="drive-logo-img"
      draggable="false"
      @error="imgFailed = true"
    />
    <span v-else class="drive-logo-fallback">{{ fallbackLabel }}</span>
  </span>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const LOGO_MAP: Record<string, string> = {
  quark: '/drives/quark.png',
  baidu: '/drives/baidu.png',
  aliyun: '/drives/aliyun.png'
}

const props = withDefaults(defineProps<{
  driver?: string
  size?: number
  radius?: number
  fallbackText?: string
  tone?: string
  alt?: string
}>(), {
  driver: '',
  size: 38,
  fallbackText: '盘',
  tone: 'violet',
  alt: ''
})

const imgFailed = ref(false)

watch(() => props.driver, () => {
  imgFailed.value = false
})

const normalizedDriver = computed(() => (props.driver || '').trim().toLowerCase())

const logoSrc = computed(() => {
  if (imgFailed.value) return ''
  return LOGO_MAP[normalizedDriver.value] || ''
})

const fallbackLabel = computed(() => (props.fallbackText || '盘').slice(0, 2))

const computedRadius = computed(() => {
  if (typeof props.radius === 'number') return props.radius
  return Math.max(4, Math.round(props.size * 0.24))
})

const boxStyle = computed(() => ({
  width: `${props.size}px`,
  height: `${props.size}px`,
  borderRadius: `${computedRadius.value}px`,
  fontSize: `${Math.max(10, Math.round(props.size * 0.38))}px`
}))
</script>

<style scoped>
.drive-logo {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  overflow: hidden;
  background: #ffffff;
  box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
  user-select: none;
  vertical-align: middle;
}

.drive-logo::after {
  content: '';
  position: absolute;
  inset: 0;
  border-radius: inherit;
  box-shadow: inset 0 0 0 1px rgba(15, 23, 42, 0.08);
  pointer-events: none;
}

.drive-logo.is-compact {
  box-shadow: none;
}

.drive-logo-img {
  width: 100%;
  height: 100%;
  display: block;
  object-fit: cover;
}

.drive-logo.is-fallback {
  background: #ebf0ff;
  color: #2546d4;
  font-weight: 800;
}

.drive-logo.is-fallback[data-tone='sky'] {
  background: #e0f2fe;
  color: #0369a1;
}

.drive-logo.is-fallback[data-tone='indigo'] {
  background: #e0e7ff;
  color: #4338ca;
}

.drive-logo-fallback {
  line-height: 1;
}
</style>
