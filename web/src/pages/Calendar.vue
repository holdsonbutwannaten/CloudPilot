<template>
  <div class="cal-page">
    <!-- 顶部类型筛选胶囊 -->
    <div class="cal-filter-bar">
      <button
        v-for="tab in filterTabs"
        :key="tab.key"
        class="cal-pill"
        :class="{ active: activeFilter === tab.key }"
        @click="activeFilter = tab.key"
      >
        {{ tab.label }}
      </button>
    </div>

    <!-- 日历主体容器 -->
    <div class="cal-board">
      <!-- 月份切换导航 -->
      <div class="cal-nav">
        <button class="cal-nav-btn" @click="shiftMonth(-1)" title="上个月">
          <svg viewBox="0 0 24 24" width="18" height="18">
            <path fill="currentColor" d="M15.41 7.41L14 6l-6 6 6 6 1.41-1.41L10.83 12z" />
          </svg>
        </button>
        <div class="cal-month-title" @click="goToday" title="点击回到本月">
          {{ viewYear }}年{{ viewMonth }}月
        </div>
        <button class="cal-nav-btn" @click="shiftMonth(1)" title="下个月">
          <svg viewBox="0 0 24 24" width="18" height="18">
            <path fill="currentColor" d="M10 6L8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z" />
          </svg>
        </button>
      </div>

      <!-- Desktop: 星期表头 + 6行 × 7列 日历网格 -->
      <template v-if="!isMobile">
        <div class="cal-weekdays">
          <div v-for="w in weekdays" :key="w" class="cal-weekday">{{ w }}</div>
        </div>

        <div class="cal-grid">
          <div
            v-for="cell in calendarCells"
            :key="cell.dateStr"
            class="cal-cell"
            :class="{
              'out-month': !cell.inMonth,
              'is-today': cell.isToday,
            }"
          >
            <div class="cal-day-num">{{ cell.day }}日</div>
            <div class="cal-events">
              <div
                v-for="ev in cell.events"
                :key="ev.id"
                class="cal-event-card"
                @click="openMedia(ev)"
              >
                <img
                  v-if="ev.poster"
                  :src="ev.poster"
                  :alt="ev.title"
                  class="ev-poster"
                  loading="lazy"
                />
                <div v-else class="ev-poster ev-poster-placeholder">
                  {{ ev.title.slice(0, 1) }}
                </div>
                <div class="ev-info">
                  <div class="ev-title" :title="ev.title">{{ ev.title }}</div>
                  <div class="ev-meta">
                    <svg viewBox="0 0 24 24" width="12" height="12" class="ev-icon">
                      <path
                        v-if="ev.media_type === 'movie'"
                        fill="currentColor"
                        d="M18 4l2 4h-3l-2-4h-2l2 4h-3l-2-4H8l2 4H7L5 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V4h-4z"
                      />
                      <path
                        v-else
                        fill="currentColor"
                        d="M21 3H3c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h5v2h8v-2h5c1.1 0 1.99-.9 1.99-2L23 5c0-1.1-.9-2-2-2zm0 14H3V5h18v12z"
                      />
                    </svg>
                    <span>{{ ev.subtitle }}</span>
                  </div>
                  <div class="ev-status" :class="{ 'is-saved': ev.in_library }">
                    <svg viewBox="0 0 24 24" width="12" height="12" class="ev-icon">
                      <path
                        v-if="ev.in_library"
                        fill="currentColor"
                        d="M12 2C6.48 2 2 6.48 2 12s4.48 10 10 10 10-4.48 10-10S17.52 2 12 2zm-2 15l-5-5 1.41-1.41L10 14.17l7.59-7.59L19 8l-9 9z"
                      />
                      <path
                        v-else
                        fill="currentColor"
                        d="M11.99 2C6.47 2 2 6.48 2 12s4.47 10 9.99 10C17.52 22 22 17.52 22 12S17.52 2 11.99 2zM12 20c-4.42 0-8-3.58-8-8s3.58-8 8-8 8 3.58 8 8-3.58 8-8 8zm.5-13H11v6l5.25 3.15.75-1.23-4.5-2.67z"
                      />
                    </svg>
                    <span>{{ ev.status_text }}</span>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </div>
      </template>

      <!-- Mobile: 紧凑月历 + 下方排期详情列表 -->
      <template v-else>
        <div class="cal-mobile-card">
          <div class="cal-mobile-weekdays">
            <div v-for="w in shortWeekdays" :key="w" class="cal-mobile-weekday">{{ w }}</div>
          </div>
          <div class="cal-mobile-grid">
            <button
              v-for="cell in calendarCells"
              :key="cell.dateStr"
              type="button"
              class="cal-mobile-cell"
              :class="{
                'out-month': !cell.inMonth,
                'is-today': cell.isToday,
                'is-selected': selectedDate === cell.dateStr,
                'has-events': cell.events.length > 0
              }"
              @click="toggleSelectDate(cell.dateStr)"
            >
              <span class="cal-mobile-day">{{ cell.day }}</span>
              <span v-if="cell.events.length" class="cal-mobile-dots">
                <span
                  v-for="(ev, idx) in cell.events.slice(0, 3)"
                  :key="ev.id || idx"
                  class="cal-mobile-dot"
                  :class="{ saved: ev.in_library }"
                ></span>
              </span>
            </button>
          </div>
        </div>

        <div class="cal-agenda">
          <div class="cal-agenda-header">
            <strong class="cal-agenda-title">
              {{ selectedDate ? `${formatAgendaDate(selectedDate)} 排期` : `${viewYear}年${viewMonth}月 全部排期` }}
            </strong>
            <button
              v-if="selectedDate"
              type="button"
              class="cal-agenda-reset"
              @click="selectedDate = ''"
            >
              查看本月全部
            </button>
          </div>

          <div v-if="mobileAgendaGroups.length" class="cal-agenda-groups">
            <div v-for="grp in mobileAgendaGroups" :key="grp.dateStr" class="cal-agenda-group">
              <div class="cal-agenda-date" :class="{ today: grp.dateStr === todayStr }">
                {{ formatAgendaDate(grp.dateStr) }}
                <span v-if="grp.dateStr === todayStr" class="cal-today-tag">今天</span>
              </div>
              <div class="cal-agenda-list">
                <div
                  v-for="ev in grp.events"
                  :key="ev.id"
                  class="cal-event-card cal-agenda-event"
                  @click="openMedia(ev)"
                >
                  <img
                    v-if="ev.poster"
                    :src="ev.poster"
                    :alt="ev.title"
                    class="ev-poster ev-poster-lg"
                    loading="lazy"
                  />
                  <div v-else class="ev-poster ev-poster-lg ev-poster-placeholder">
                    {{ ev.title.slice(0, 1) }}
                  </div>
                  <div class="ev-info">
                    <div class="ev-title ev-title-wrap">{{ ev.title }}</div>
                    <div class="ev-meta">
                      <span>{{ ev.media_type === 'movie' ? '电影' : '电视剧' }} · {{ ev.subtitle }}</span>
                    </div>
                    <div class="ev-status" :class="{ 'is-saved': ev.in_library }">
                      <span>{{ ev.status_text }}</span>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div v-else class="cal-agenda-empty">
            {{ selectedDate ? '当天暂无订阅排期' : '本月暂无订阅排期' }}
          </div>
        </div>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import { useViewport } from '../composables/useViewport'

const { isMobile } = useViewport()
const router = useRouter()

const filterTabs = [
  { key: 'all', label: '全部' },
  { key: 'movie', label: '电影' },
  { key: 'tv', label: '电视剧' },
] as const

const activeFilter = ref<'all' | 'movie' | 'tv'>('all')
const weekdays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
const shortWeekdays = ['一', '二', '三', '四', '五', '六', '日']

const now = new Date()
const viewYear = ref(now.getFullYear())
const viewMonth = ref(now.getMonth() + 1) // 1-12
const selectedDate = ref('')
const events = ref<any[]>([])

function fmtDateStr(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

const todayStr = fmtDateStr(now)

function shiftMonth(delta: number) {
  let y = viewYear.value
  let m = viewMonth.value + delta
  if (m < 1) {
    m = 12
    y -= 1
  } else if (m > 12) {
    m = 1
    y += 1
  }
  viewYear.value = y
  viewMonth.value = m
  selectedDate.value = ''
}

function goToday() {
  const t = new Date()
  viewYear.value = t.getFullYear()
  viewMonth.value = t.getMonth() + 1
  selectedDate.value = ''
}

function toggleSelectDate(dateStr: string) {
  selectedDate.value = selectedDate.value === dateStr ? '' : dateStr
}

function formatAgendaDate(dateStr: string) {
  const parts = dateStr.split('-').map(Number)
  if (parts.length !== 3 || parts.some(Number.isNaN)) return dateStr
  const d = new Date(parts[0], parts[1] - 1, parts[2])
  const wd = weekdays[(d.getDay() + 6) % 7]
  return `${parts[1]}月${parts[2]}日 · ${wd}`
}

const eventsByDate = computed(() => {
  const map: Record<string, any[]> = {}
  for (const ev of events.value) {
    if (activeFilter.value !== 'all' && ev.media_type !== activeFilter.value) {
      continue
    }
    const d = ev.date
    if (!d) continue
    if (!map[d]) map[d] = []
    map[d].push(ev)
  }
  return map
})

const calendarCells = computed(() => {
  const y = viewYear.value
  const m = viewMonth.value - 1 // 0-indexed
  const firstOfMonth = new Date(y, m, 1)
  // Convert Sunday=0..Saturday=6 into Monday=0..Sunday=6
  const startOffset = (firstOfMonth.getDay() + 6) % 7
  const gridStart = new Date(y, m, 1 - startOffset)

  const cells = []
  for (let i = 0; i < 42; i++) {
    const d = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i)
    const dateStr = fmtDateStr(d)
    cells.push({
      dateStr,
      day: d.getDate(),
      inMonth: d.getMonth() === m && d.getFullYear() === y,
      isToday: dateStr === todayStr,
      events: eventsByDate.value[dateStr] || [],
    })
  }
  return cells
})

const mobileAgendaGroups = computed(() => {
  if (selectedDate.value) {
    const list = eventsByDate.value[selectedDate.value] || []
    return list.length ? [{ dateStr: selectedDate.value, events: list }] : []
  }
  const monthPrefix = `${viewYear.value}-${String(viewMonth.value).padStart(2, '0')}-`
  return Object.keys(eventsByDate.value)
    .filter((d) => d.startsWith(monthPrefix))
    .sort()
    .map((dateStr) => ({ dateStr, events: eventsByDate.value[dateStr] }))
})

function openMedia(ev: any) {
  router.push({
    path: '/media',
    query: {
      media_source: 'themoviedb',
      media_id: String(ev.tmdb_id || ''),
      title: ev.title,
      year: ev.year || '',
      type: ev.media_type === 'movie' ? '电影' : '电视剧',
    },
  })
}

async function load() {
  const d = await api.calendar()
  events.value = d.events || []
}

onMounted(load)
</script>

<style scoped>
.cal-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.cal-filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
}

.cal-pill {
  border: none;
  outline: none;
  background: #ebeef5;
  color: #4b5563;
  font-size: 13px;
  font-weight: 500;
  padding: 5px 14px;
  border-radius: 8px;
  cursor: pointer;
  transition: all 0.16s ease;
}

.cal-pill:hover {
  background: #e2e6f0;
  color: #1f2937;
}

.cal-pill.active {
  background: #ebf0ff;
  color: #2546d4;
  font-weight: 600;
}

.cal-board {
  background: transparent;
  display: flex;
  flex-direction: column;
}

.cal-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px 4px 14px;
}

.cal-nav-btn {
  width: 32px;
  height: 32px;
  border: none;
  background: transparent;
  color: #475569;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}

.cal-nav-btn:hover {
  background: rgba(59, 99, 246, 0.12);
  color: #2546d4;
}

.cal-month-title {
  font-size: 16px;
  font-weight: 600;
  color: #1e293b;
  cursor: pointer;
  user-select: none;
}

.cal-weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-bottom: 1px solid #e2e8f0;
}

.cal-weekday {
  text-align: center;
  padding: 10px 0;
  font-size: 12.5px;
  font-weight: 600;
  color: #475569;
}

.cal-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-left: 1px solid #e5e7eb;
}

.cal-cell {
  min-height: 122px;
  padding: 6px 8px 8px;
  border-right: 1px solid #e5e7eb;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: transparent;
  transition: background 0.15s ease;
}

.cal-cell.is-today {
  background: #ebf0ff;
}

.cal-day-num {
  text-align: right;
  font-size: 12.5px;
  font-weight: 500;
  color: #1e293b;
  line-height: 1.4;
  padding-right: 2px;
}

.cal-cell.out-month .cal-day-num {
  color: #94a3b8;
  font-weight: 400;
}

.cal-events {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.cal-event-card {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  background: #f8f9fc;
  border: 1px solid #e5e7ef;
  border-radius: 8px;
  cursor: pointer;
  transition: transform 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease;
}

.cal-event-card:hover {
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(59, 99, 246, 0.14);
  border-color: #93aafd;
  background: #ffffff;
}

.ev-poster {
  width: 38px;
  height: 54px;
  border-radius: 5px;
  object-fit: cover;
  flex-shrink: 0;
  background: #e2e8f0;
}

.ev-poster-placeholder {
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 700;
  color: #2546d4;
  background: #ebf0ff;
}

.ev-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ev-title {
  font-size: 12.5px;
  font-weight: 600;
  color: #1e293b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ev-meta,
.ev-status {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: #64748b;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ev-status.is-saved {
  color: #059669;
}

.ev-icon {
  flex-shrink: 0;
  opacity: 0.85;
}

@media (max-width: 960px) {
  .cal-cell {
    min-height: 92px;
    padding: 4px;
  }
  .ev-poster {
    width: 28px;
    height: 40px;
  }
}

/* Mobile Compact Calendar + Agenda */
.cal-mobile-card {
  background: #ffffff;
  border-radius: 14px;
  padding: 10px 8px 12px;
  box-shadow: 0 2px 12px rgba(34, 41, 47, 0.045);
}

.cal-mobile-weekdays {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  margin-bottom: 4px;
}

.cal-mobile-weekday {
  text-align: center;
  font-size: 11.5px;
  font-weight: 600;
  color: #64748b;
  padding: 4px 0;
}

.cal-mobile-grid {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 2px;
}

.cal-mobile-cell {
  border: 1.5px solid transparent;
  background: transparent;
  border-radius: 10px;
  min-height: 44px;
  padding: 4px 2px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  cursor: pointer;
  color: #1e293b;
  font: inherit;
}

.cal-mobile-cell.out-month {
  color: #cbd5e1;
}

.cal-mobile-cell.is-today {
  background: #ebf0ff;
  color: #2546d4;
  font-weight: 700;
}

.cal-mobile-cell.is-selected {
  border-color: #3b63f6;
  background: #3b63f6;
  color: #ffffff;
}

.cal-mobile-day {
  font-size: 13px;
  line-height: 1.2;
}

.cal-mobile-dots {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 6px;
}

.cal-mobile-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: #3b63f6;
}

.cal-mobile-dot.saved {
  background: #16a34a;
}

.cal-mobile-cell.is-selected .cal-mobile-dot {
  background: #ffffff;
}

.cal-agenda {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.cal-agenda-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 2px;
}

.cal-agenda-title {
  font-size: 14.5px;
  color: #1e293b;
}

.cal-agenda-reset {
  border: 0;
  background: #ebf0ff;
  color: #2546d4;
  font-size: 12px;
  font-weight: 600;
  padding: 4px 10px;
  border-radius: 999px;
  cursor: pointer;
}

.cal-agenda-groups {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.cal-agenda-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cal-agenda-date {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 600;
  color: #475569;
  padding: 0 2px;
}

.cal-agenda-date.today {
  color: #2546d4;
}

.cal-today-tag {
  background: #ebf0ff;
  color: #2546d4;
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 999px;
}

.cal-agenda-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cal-agenda-event {
  background: #ffffff;
  padding: 10px 12px;
  border-radius: 12px;
  gap: 10px;
}

.ev-poster-lg {
  width: 44px;
  height: 64px;
  border-radius: 6px;
}

.ev-title-wrap {
  white-space: normal;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  font-size: 14px;
}

.cal-agenda-empty {
  background: #ffffff;
  border-radius: 12px;
  padding: 28px 16px;
  text-align: center;
  color: #94a3b8;
  font-size: 13px;
}
</style>
