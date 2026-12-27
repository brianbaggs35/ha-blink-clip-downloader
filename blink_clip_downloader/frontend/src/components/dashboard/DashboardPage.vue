<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Button from 'primevue/button'
import Message from 'primevue/message'
import Tag from 'primevue/tag'
import { getAiUsage } from '../../api/ai'
import { getBatteryStatus } from '../../api/battery'
import { getAiBudget } from '../../api/budget'
import { getCameraHealth } from '../../api/cameraHealth'
import { downloadNow, getCameras, getStats } from '../../api/clips'
import { fmtTs, fmtUsd, fmtUsedStorage } from '../../api/constants'
import { getDashboard } from '../../api/dashboard'
import { getSyncModules } from '../../api/syncModule'
import type {
  AiBudget,
  AiUsage,
  BatteryStatus,
  CameraHealthDevice,
  CameraStat,
  DashboardData,
  LibraryStats,
  SyncModuleInfo,
} from '../../api/types'
import { useVisiblePolling } from '../../composables/useVisiblePolling'
import { useClipViewerStore } from '../../stores/clipViewer'
import { useConnectionStore } from '../../stores/connection'
import { useRefreshStore } from '../../stores/refresh'
import { useThemeStore } from '../../stores/theme'
import { useToastStore } from '../../stores/toast'
import ChartView from '../charts/ChartView.vue'
import { SPARK_OPTIONS, axisOptions, ringOptions } from '../charts/options'
import { SERIES_COLORS } from '../charts/palette'
import LoadingIndicator from '../layout/LoadingIndicator.vue'
import type { TabName } from '../layout/tabs'
import {
  armState,
  cameraRows,
  comparedWithYesterday,
  greeting,
  hourSeries,
  plural,
  spark,
  verdictRows,
  verdictSeries,
} from './dashboardFigures'

const emit = defineEmits<{ navigate: [tab: TabName] }>()

const clipViewer = useClipViewerStore()
const connection = useConnectionStore()
const refresh = useRefreshStore()
const theme = useThemeStore()
const toast = useToastStore()

const data = ref<DashboardData | null>(null)
const loading = ref(true)
const failed = ref(false)
const stats = ref<LibraryStats | null>(null)
const cameras = ref<CameraStat[]>([])
const health = ref<CameraHealthDevice[]>([])
const batteries = ref<BatteryStatus[]>([])
const modules = ref<SyncModuleInfo[]>([])
const usage = ref<AiUsage | null>(null)
const budget = ref<AiBudget | null>(null)
const now = ref(new Date())
const downloading = ref(false)

// The page reloads on a timer as well as on demand, so a slow earlier answer
// must not paint over a newer one.
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  now.value = new Date()
  // Each part stands on its own: a tile whose request fails is left as it was
  // rather than blanking the page.
  const part = async <T,>(request: Promise<T>, apply: (value: T) => void) => {
    try {
      const value = await request
      if (seq === requestSeq) apply(value)
    } catch {
      /* the tile keeps what it had */
    }
  }
  await Promise.all([
    getDashboard().then(
      (value) => {
        if (seq !== requestSeq) return
        data.value = value
        failed.value = false
      },
      () => {
        if (seq === requestSeq) failed.value = true
      },
    ),
    part(getStats(), (value) => {
      stats.value = value
      if (value.connected !== undefined) connection.setConnected(value.connected)
    }),
    part(getCameras(), (value) => (cameras.value = value)),
    part(getCameraHealth(), (value) => (health.value = value.devices)),
    part(getBatteryStatus(), (value) => (batteries.value = value)),
    part(getSyncModules(), (value) => (modules.value = value)),
    part(getAiUsage(), (value) => (usage.value = value)),
    part(getAiBudget(), (value) => (budget.value = value)),
  ])
  if (seq === requestSeq) loading.value = false
}

const poll = useVisiblePolling(load, 60_000)
onMounted(() => {
  void load()
  poll.start()
})
watch(() => refresh.tick, load)

async function download() {
  downloading.value = true
  try {
    await downloadNow()
    toast.show('Checking Blink for new clips')
  } catch {
    toast.show('Could not start a download', true)
  } finally {
    downloading.value = false
  }
}

const aiOn = computed(() => usage.value?.enabled === true)
const arm = computed(() => armState(modules.value))

const costShown = computed(() => Boolean(budget.value?.enabled && budget.value.paid))
const costLine = computed(() => {
  const cost = (usage.value?.daily ?? []).slice(-7).map((d) => d.cost ?? 0)
  return spark(cost)
})

const storageTile = computed(() => {
  const tile = { key: 'storage', label: 'Storage used', icon: 'pi-database', tone: '', line: null }
  // No figures is not the same as an empty library.
  if (!stats.value) return { ...tile, value: '—', note: 'Not available right now' }
  return {
    ...tile,
    value: fmtUsedStorage(stats.value.disk?.used_mb ?? 0),
    note: plural(stats.value.total_count ?? 0, 'clip') + ' kept',
  }
})

const tiles = computed(() => {
  const d = data.value as DashboardData
  // The server always sends a week, today last.
  const days = d.days
  const current = days.at(-1)!
  const yesterday = days.at(-2)!
  const list = [
    {
      key: 'clips',
      label: 'Clips today',
      value: String(current.clips),
      note: comparedWithYesterday(current.clips, yesterday.clips),
      icon: 'pi-video',
      tone: '',
      line: spark(days.map((day) => day.clips)),
    },
  ]
  if (aiOn.value) {
    list.push({
      key: 'attention',
      label: 'Need a look',
      value: String(current.attention),
      note: current.attention ? 'Flagged today' : 'Nothing flagged today',
      icon: 'pi-exclamation-triangle',
      tone: current.attention ? 'warn' : 'ok',
      line: spark(
        days.map((day) => day.attention),
        '#d97706',
      ),
    })
  }
  if (d.detection) {
    list.push({
      key: 'people',
      label: 'Clips with people',
      value: String(current.people),
      note: current.household ? `${current.household} with household` : 'Today',
      icon: 'pi-users',
      tone: '',
      line: spark(
        days.map((day) => day.people),
        SERIES_COLORS[1],
      ),
    })
  } else {
    list.push({
      key: 'week',
      label: 'Clips this week',
      value: String(days.reduce((sum, day) => sum + day.clips, 0)),
      note: 'Past 7 days',
      icon: 'pi-calendar',
      tone: '',
      line: null,
    })
  }
  if (costShown.value) {
    const b = budget.value as AiBudget
    list.push({
      key: 'cost',
      label: 'AI cost this month',
      value: fmtUsd(b.spent_usd),
      note: b.monthly_usd ? `${Math.round((b.spent_usd / b.monthly_usd) * 100)}% of budget` : 'No budget set',
      icon: 'pi-dollar',
      tone: b.level === 'limit' || b.level === 'warning' ? 'warn' : 'ok',
      line: costLine.value,
    })
  } else {
    list.push(storageTile.value)
  }
  return list
})

const rows = computed(() => cameraRows(cameras.value, health.value, batteries.value))

interface Attention {
  key: string
  icon: string
  tone: string
  title: string
  meta: string
  action: string
  go: () => void
}

const attention = computed<Attention[]>(() => {
  const clips: Attention[] = (data.value?.attention ?? []).map((clip) => ({
    key: `clip-${clip.clip_id}`,
    icon: 'pi-exclamation-triangle',
    tone: 'bad',
    title: clip.summary || 'A clip needs a look',
    meta: `${clip.camera} · ${fmtTs(clip.timestamp)}`,
    action: 'Review',
    go: () => clipViewer.requestOpen(clip.clip_id),
  }))
  const devices: Attention[] = health.value
    .filter((d) => d.status !== 'healthy' && d.status !== 'unknown')
    .map((d) => ({
      key: `${d.kind}-${d.name}`,
      icon: 'pi-wifi',
      tone: 'warn',
      title: `${d.name} ${d.status === 'weak_wifi' ? 'has weak Wi-Fi' : 'is offline'}`,
      // The signal reading only explains a weak one.
      meta: (d.status === 'weak_wifi' && d.wifi) || (d.kind === 'sync_module' ? 'Sync Module' : 'Camera'),
      action: 'Details',
      go: () => emit('navigate', 'status'),
    }))
  const low: Attention[] = batteries.value
    .filter((b) => b.battery_state === 'low')
    .map((b) => ({
      key: `battery-${b.camera}`,
      icon: 'pi-bolt',
      tone: 'warn',
      title: `${b.camera} battery is low`,
      meta: b.battery_voltage ? `${(b.battery_voltage / 100).toFixed(2)} V` : 'Replace it soon',
      action: 'Details',
      go: () => emit('navigate', 'status'),
    }))
  return [...clips, ...devices, ...low]
})

const subtitle = computed(() => {
  const date = now.value.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })
  const count = attention.value.length
  const need = plural(count, 'thing needs', 'things need')
  return `${date} · ${count ? need + ' a look' : 'all quiet'}`
})

const verdicts = computed(() => verdictRows((data.value as DashboardData).today))
const verdictTotal = computed(() => verdicts.value.reduce((sum, v) => sum + v.count, 0))
const verdictChart = computed(() => verdictSeries((data.value as DashboardData).today, theme.isDark))
const verdictOptions = computed(() => ringOptions((value) => plural(value, 'clip')))
const verdictDescription = computed(() => {
  const counts = verdicts.value.map((v) => v.label + ' ' + v.count)
  return `Today's clips: ${counts.join(', ')}`
})

const hourChart = computed(() => hourSeries(data.value as DashboardData, theme.isDark))
const hourOptions = computed(() =>
  axisOptions(theme.isDark, { stacked: true, legend: (data.value as DashboardData).detection }),
)
const hourDescription = computed(() => {
  const total = (data.value as DashboardData).hours.reduce(
    (sum, h) => sum + h.person + h.vehicle + h.animal + h.other,
    0,
  )
  return `Clips in each of the past 24 hours, ${plural(total, 'clip')} in all`
})
</script>

<template>
  <div class="dashboard">
    <header class="dash-head">
      <div class="dash-title">
        <h2>{{ greeting(now.getHours()) }}</h2>
        <p data-testid="dash-subtitle">{{ subtitle }}</p>
      </div>
      <div class="dash-actions">
        <Tag
          v-if="arm"
          data-testid="dash-arm"
          class="dash-arm"
          :severity="arm.severity"
          :value="arm.label"
          icon="pi pi-shield"
          title="Arm or disarm on the Sync Module page"
        />
        <!-- A phone's header already has this button. -->
        <Button
          class="dash-download"
          label="Download now"
          icon="pi pi-download"
          :loading="downloading"
          @click="download"
        />
      </div>
    </header>

    <Message v-if="failed" severity="error" :closable="false">The dashboard could not be loaded.</Message>
    <div v-if="loading && !data" class="dash-loading"><LoadingIndicator /></div>

    <template v-else-if="data">
      <div class="dash-tiles">
        <div v-for="tile in tiles" :key="tile.key" class="dash-box dash-tile" :data-tile="tile.key">
          <div class="dash-between">
            <span class="dash-label">{{ tile.label }}</span>
            <span class="dash-icon" :class="tile.tone" aria-hidden="true"><i class="pi" :class="tile.icon" /></span>
          </div>
          <b class="dash-value">{{ tile.value }}</b>
          <div class="dash-between">
            <span class="dash-note">{{ tile.note }}</span>
            <div v-if="tile.line" class="dash-spark" aria-hidden="true">
              <ChartView type="line" :data="tile.line" :options="SPARK_OPTIONS" :description="`${tile.label} trend`" />
            </div>
          </div>
        </div>
      </div>

      <div class="dash-row" :class="{ single: !aiOn }">
        <section class="dash-box" aria-labelledby="dash-attention">
          <div class="dash-between">
            <h3 id="dash-attention">Needs your attention</h3>
            <Button
              label="All clips"
              icon="pi pi-arrow-right"
              icon-pos="right"
              text
              size="small"
              @click="emit('navigate', 'library')"
            />
          </div>
          <p v-if="!attention.length" class="dash-empty">Nothing needs your attention.</p>
          <ul v-else class="dash-list">
            <li v-for="item in attention" :key="item.key" class="dash-item">
              <span class="dash-icon" :class="item.tone" aria-hidden="true"><i class="pi" :class="item.icon" /></span>
              <div class="dash-item-text">
                <b :title="item.title">{{ item.title }}</b>
                <span class="dash-note">{{ item.meta }}</span>
              </div>
              <Button
                :label="item.action"
                :aria-label="`${item.action}: ${item.title}`"
                size="small"
                severity="secondary"
                outlined
                @click="item.go"
              />
            </li>
          </ul>
        </section>

        <section v-if="aiOn" class="dash-box dash-verdicts" aria-labelledby="dash-today">
          <h3 id="dash-today">Today’s clips</h3>
          <p v-if="!verdictTotal" class="dash-empty">No clips yet today.</p>
          <template v-else>
            <div class="dash-ring">
              <ChartView
                type="doughnut"
                :data="verdictChart"
                :options="verdictOptions"
                :description="verdictDescription"
              />
              <div class="dash-ring-total">
                <b>{{ verdictTotal }}</b>
                <span class="dash-note">{{ verdictTotal === 1 ? 'clip' : 'clips' }}</span>
              </div>
            </div>
            <ul class="dash-key">
              <li v-for="v in verdicts" :key="v.label" class="dash-between">
                <span><i class="dash-dot" :style="{ background: v.color }" />{{ v.label }}</span>
                <b>{{ v.count }}</b>
              </li>
            </ul>
          </template>
        </section>
      </div>

      <div class="dash-row">
        <section class="dash-box dash-hours" aria-labelledby="dash-hours">
          <div class="dash-between">
            <h3 id="dash-hours">Activity by hour</h3>
            <span class="dash-note">Past 24 hours</span>
          </div>
          <div class="dash-chart">
            <ChartView type="bar" :data="hourChart" :options="hourOptions" :description="hourDescription" />
          </div>
        </section>

        <section class="dash-box" aria-labelledby="dash-cameras">
          <h3 id="dash-cameras">Cameras</h3>
          <p v-if="!rows.length" class="dash-empty">No cameras yet.</p>
          <ul v-else class="dash-list">
            <li v-for="camera in rows" :key="camera.name" class="dash-item">
              <i class="pi pi-video dash-note" aria-hidden="true" />
              <div class="dash-item-text">
                <b :title="camera.name">{{ camera.name }}</b>
                <span class="dash-note">{{
                  camera.lastSeen ? `Last clip ${fmtTs(camera.lastSeen)}` : 'No clips yet'
                }}</span>
              </div>
              <Tag v-if="camera.state" :severity="camera.state.severity" :value="camera.state.label" />
            </li>
          </ul>
        </section>
      </div>
    </template>
  </div>
</template>

<style scoped>
.dashboard {
  width: 100%;
  max-width: 1200px;
  margin: 0 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 0.9rem;
}
.dash-head,
.dash-actions,
.dash-between {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.6rem;
}
.dash-head {
  flex-wrap: wrap;
}
.dash-title h2 {
  margin: 0;
}
.dash-title p {
  margin: 0;
  color: var(--muted);
  font-size: 0.85rem;
}
.dash-actions {
  flex-wrap: wrap;
}
.dash-arm {
  padding: 0.45rem 0.7rem;
}
.dash-loading {
  padding: 2rem;
}
.dash-tiles {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 0.9rem;
}
.dash-row {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
  gap: 0.9rem;
}
.dash-row.single {
  grid-template-columns: minmax(0, 1fr);
}
.dash-box {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  padding: 0.9rem 1rem;
  min-width: 0;
}
.dash-box h3 {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 700;
}
.dash-tile {
  display: flex;
  flex-direction: column;
  gap: 0.35rem;
}
.dash-label,
.dash-note {
  color: var(--muted);
  font-size: 0.78rem;
}
.dash-value {
  font-size: 1.6rem;
  font-weight: 800;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
}
.dash-spark {
  width: 84px;
  height: 30px;
  flex: 0 1 84px;
  min-width: 0;
}
.dash-icon {
  flex: none;
  display: grid;
  place-items: center;
  width: 2rem;
  height: 2rem;
  border-radius: 0.6rem;
  background: var(--card-hover);
  color: var(--accent-text);
}
.dash-icon.ok {
  color: var(--success);
}
.dash-icon.warn {
  color: var(--warn);
}
.dash-icon.bad {
  color: var(--danger);
}
.dash-list,
.dash-key {
  list-style: none;
  margin: 0;
  padding: 0;
}
.dash-item {
  display: flex;
  align-items: center;
  gap: 0.6rem;
  padding: 0.55rem 0;
  border-top: 1px solid var(--border);
}
.dash-item:first-child {
  border-top: 0;
}
.dash-item-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.dash-item-text b {
  font-size: 0.85rem;
  overflow: hidden;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow-wrap: anywhere;
}
.dash-empty {
  color: var(--muted);
  font-size: 0.85rem;
  margin: 0.8rem 0 0.2rem;
}
.dash-verdicts {
  display: flex;
  flex-direction: column;
  gap: 0.6rem;
}
.dash-ring {
  position: relative;
  height: 130px;
}
.dash-ring-total {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  pointer-events: none;
}
.dash-ring-total b {
  font-size: 1.4rem;
  font-weight: 800;
}
.dash-key li {
  font-size: 0.82rem;
  padding: 0.15rem 0;
}
.dash-dot {
  display: inline-block;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  margin-right: 0.45rem;
}
.dash-hours {
  display: flex;
  flex-direction: column;
  gap: 0.5rem;
}
.dash-chart {
  flex: 1;
  min-height: 200px;
}
@media (max-width: 900px) {
  .dash-tiles {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .dash-row {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 600px) {
  .dash-tiles {
    gap: 0.6rem;
  }
  .dash-box {
    padding: 0.7rem 0.75rem;
  }
  .dash-spark,
  .dash-download {
    display: none;
  }
}
</style>
