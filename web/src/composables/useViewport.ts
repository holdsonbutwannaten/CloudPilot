import { readonly, ref } from 'vue'

const isMobileRef = ref(false)
const isTabletRef = ref(false)
let initialized = false

function initViewport() {
  if (initialized || typeof window === 'undefined' || !window.matchMedia) return
  initialized = true

  const mobileMq = window.matchMedia('(max-width: 768px)')
  const tabletMq = window.matchMedia('(max-width: 960px)')

  const sync = () => {
    isMobileRef.value = mobileMq.matches
    isTabletRef.value = tabletMq.matches
  }
  sync()

  const attach = (mq: MediaQueryList) => {
    if (typeof mq.addEventListener === 'function') {
      mq.addEventListener('change', sync)
    } else if (typeof (mq as any).addListener === 'function') {
      ;(mq as any).addListener(sync)
    }
  }
  attach(mobileMq)
  attach(tabletMq)
}

export function useViewport() {
  initViewport()
  return {
    isMobile: readonly(isMobileRef),
    isTablet: readonly(isTabletRef)
  }
}
