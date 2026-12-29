<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Card from 'primevue/card'
import Message from 'primevue/message'
import Skeleton from 'primevue/skeleton'
import BudgetBanner from '../budget/BudgetBanner.vue'
import { getActivity, getCameras, getStats } from '../../api/clips'
import { getAiStatus } from '../../api/ai'
import { getBatteryStatus } from '../../api/battery'
import { fmtTs, fmtUsedStorage, providerLabel } from '../../api/constants'
import type { ActivityRow, AiStatus, BatteryStatus, CameraStat, DiskStats, LibraryStats } from '../../api/types'
import ActivityChart from './ActivityChart.vue'
import BatteryHistoryModal from './BatteryHistoryModal.vue'
import BatteryStatusStrip from './BatteryStatusStrip.vue'
import CameraHealthCard from './CameraHealthCard.vue'
import { useConnectionStore } from '../../stores/connection'
import { useDateFilterStore } from '../../stores/dateFilter'
import { useRefreshStore } from '../../stores/refresh'

const loading = ref(true)
const error = ref(false)
const stats = ref<LibraryStats | null>(null)
const cameras = ref<CameraStat[]>([])
const activity = ref<ActivityRow[]>([])
const aiStatus = ref<AiStatus | null>(null)
const batteryStatus = ref<BatteryStatus[]>([])
const selectedBatteryCamera = ref<string | null>(null)
const selectedBatteryReading = computed(() => batteryStatus.value.find((r) => r.camera === selectedBatteryCamera.value))

const connection = useConnectionStore()
const dateFilter = useDateFilterStore()
const refresh = useRefreshStore()

const diskPct = computed(() => {
  const disk = stats.value?.disk
  if (!disk?.quota_bytes) return null
  return Math.min(100, (disk.used_bytes / disk.quota_bytes) * 100)
})
const diskClass = computed(() => {
  const pct = diskPct.value
  if (pct == null) return 'ok'
  if (pct > 90) return 'danger'
  if (pct > 70) return 'warn'
  return 'ok'
})
const frameStats = computed(() => aiStatus.value?.analysis_stats)
const downloadRetries = computed(() => stats.value?.download_retries)
// When the newest clip the Library holds was recorded, so a feed that has
// stopped shows here instead of only as an empty Library. Stale after a day
// while Blink is connected: a quiet night is not.
const STALE_CLIP_MS = 24 * 60 * 60 * 1000
const newestClip = computed(() => {
  const at = stats.value?.newest_clip_at
  if (!at) return null
  const ms = Date.parse(at)
  if (Number.isNaN(ms)) return null
  return { text: fmtTs(at), stale: Boolean(stats.value?.connected) && Date.now() - ms > STALE_CLIP_MS }
})

// Room left before the quota, in MB like `used_mb`. Never negative: the folder
// can be past the quota while cleanup has nothing it may delete.
function quotaFreeMb(disk: DiskStats): number {
  return Math.round((Math.max(0, disk.quota_bytes - disk.used_bytes) / 1024 ** 2) * 10) / 10
}

function clipCount(n: number): string {
  return `${n} clip${n === 1 ? '' : 's'}`
}

// Mount and the shared refresh signal both call this, with no inherent
// ordering — and that signal fires from other tabs' actions, not just a
// manual refresh, so a slow earlier response could repaint older numbers
// over newer ones while the page is simply being read.
let requestSeq = 0

async function load() {
  const seq = ++requestSeq
  // Only while there is nothing on screen yet: a background refresh must
  // not replace a dashboard someone is reading with skeleton cards.
  if (!stats.value) loading.value = true
  error.value = false
  try {
    const [statsRes, camsRes, actRes, aiRes, batteryRes] = await Promise.all([
      getStats(),
      getCameras(),
      getActivity(7),
      getAiStatus().catch(() => null),
      getBatteryStatus(),
    ])
    if (seq !== requestSeq) return
    stats.value = statsRes
    cameras.value = camsRes
    activity.value = actRes
    aiStatus.value = aiRes
    batteryStatus.value = batteryRes
    if (typeof statsRes.connected === 'boolean') connection.setConnected(statsRes.connected)
  } catch {
    if (seq === requestSeq) error.value = true
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

function onSelectDate(date: string) {
  dateFilter.requestDate(date)
}

onMounted(load)
watch(() => refresh.tick, load)
</script>

<template>
  <div class="status-page">
    <h2>Status</h2>
    <BudgetBanner />
    <div v-if="loading" id="status-grid" class="status-grid" style="width: 100%">
      <Card v-for="i in 4" :key="i">
        <template #title><Skeleton width="55%" height="1.1rem" /></template>
        <template #content>
          <div style="display: flex; flex-direction: column; gap: 0.5rem">
            <Skeleton height="0.85rem" />
            <Skeleton height="0.85rem" />
            <Skeleton height="0.85rem" width="70%" />
          </div>
        </template>
      </Card>
    </div>
    <div v-else-if="error" style="padding: 2rem; width: 100%; color: var(--danger)">Failed to load status.</div>
    <div v-else id="status-page-content">
      <BatteryStatusStrip
        v-if="batteryStatus.length"
        :readings="batteryStatus"
        @select-camera="selectedBatteryCamera = $event"
      />
      <Message v-if="downloadRetries?.quiet_hours" severity="warn" :closable="false" data-testid="quiet-feed">
        Blink has not listed a new clip for {{ downloadRetries.quiet_hours }} hours. Your saved clips are still in the
        Library. If your cameras have recorded since, check the add-on log and that the add-on is up to date.
      </Message>
      <div id="status-grid" class="status-grid">
        <Card>
          <template #title><h3 style="margin: 0; font: inherit; color: inherit">📡 Blink Connection</h3></template>
          <template #content>
            <div class="status-row">
              <span class="lbl">Status</span>
              <span class="val" :class="stats?.connected ? 'ok' : 'err'">{{
                stats?.connected ? 'Connected' : 'Disconnected'
              }}</span>
            </div>
            <div v-if="stats?.account_id" class="status-row">
              <span class="lbl">Account ID</span>
              <span class="val">{{ stats.account_id }}</span>
            </div>
            <div v-if="stats?.last_download" class="status-row">
              <span class="lbl">Last download</span>
              <span class="val wrap">{{ fmtTs(stats.last_download) }}</span>
            </div>
            <div v-if="downloadRetries?.retrying" class="status-row" data-testid="download-retrying">
              <span class="lbl">Retrying downloads</span>
              <span class="val warn">{{ clipCount(downloadRetries.retrying) }}</span>
            </div>
            <div
              v-if="downloadRetries?.given_up"
              class="status-row"
              data-testid="download-given-up"
              title="Blink never delivered these clips after more than 6 hours of retries. The add-on log names each one."
            >
              <span class="lbl">Downloads given up (7 days)</span>
              <span class="val err">{{ clipCount(downloadRetries.given_up) }}</span>
            </div>
          </template>
        </Card>

        <Card>
          <template #title><h3 style="margin: 0; font: inherit; color: inherit">📚 Clip Library</h3></template>
          <template #content>
            <div class="status-row">
              <span class="lbl">Total clips</span>
              <span class="val">{{ stats?.total_count ?? 0 }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Today</span>
              <span class="val">{{ stats?.today_count ?? 0 }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">This week</span>
              <span class="val">{{ stats?.week_count ?? 0 }}</span>
            </div>
            <div v-if="newestClip" class="status-row" data-testid="newest-clip">
              <span class="lbl">Newest clip</span>
              <span class="val wrap" :class="newestClip.stale ? 'warn' : ''">{{ newestClip.text }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Starred</span>
              <span class="val">{{ stats?.starred_count ?? 0 }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Archived</span>
              <span class="val">{{ stats?.archived_count ?? 0 }}</span>
            </div>
          </template>
        </Card>

        <Card v-if="stats?.disk">
          <template #title><h3 style="margin: 0; font: inherit; color: inherit">💾 Storage</h3></template>
          <template #content>
            <div class="status-row">
              <span class="lbl">Used</span>
              <span class="val" :class="diskClass">{{ fmtUsedStorage(stats.disk.used_mb) }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Free (disk)</span>
              <span class="val">{{ stats.disk.free_gb }} GB</span>
            </div>
            <template v-if="stats.disk.quota_bytes">
              <div class="status-row">
                <span class="lbl">Free (quota)</span>
                <span class="val">{{ fmtUsedStorage(quotaFreeMb(stats.disk)) }}</span>
              </div>
              <div class="status-row">
                <span class="lbl">Quota</span>
                <span class="val">{{ stats.disk.quota_gb }} GB</span>
              </div>
              <div class="prog-bar">
                <div class="prog-fill" :class="diskClass" :style="{ width: `${(diskPct || 0).toFixed(1)}%` }"></div>
              </div>
            </template>
          </template>
        </Card>

        <Card v-if="frameStats?.total_frames_analyzed">
          <template #title><h3 style="margin: 0; font: inherit; color: inherit">🖼️ Frames Analyzed</h3></template>
          <template #content>
            <div class="status-row">
              <span class="lbl">Total frames</span>
              <span class="val">{{ frameStats.total_frames_analyzed }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Today</span>
              <span class="val">{{ frameStats.frames_analyzed_today || 0 }}</span>
            </div>
          </template>
        </Card>

        <Card v-if="cameras.length">
          <template #title
            ><h3 style="margin: 0; font: inherit; color: inherit">📷 Cameras ({{ cameras.length }})</h3></template
          >

          <template #content>
            <div v-for="cam in cameras" :key="cam.camera" class="status-row">
              <span class="lbl">{{ cam.camera }}</span>
              <span class="val">{{ cam.total || 0 }} clips — {{ cam.today || 0 }} today</span>
            </div>
          </template>
        </Card>

        <CameraHealthCard />

        <Card v-if="aiStatus?.enabled">
          <template #title><h3 style="margin: 0; font: inherit; color: inherit">🤖 AI Analysis</h3></template>
          <template #content>
            <div class="status-row">
              <span class="lbl">Status</span>
              <span class="val" :class="aiStatus.ai_online ? 'ok' : 'err'">{{
                aiStatus.ai_online ? 'Online' : 'Offline'
              }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Provider</span>
              <span class="val">{{ providerLabel(aiStatus.provider) }}</span>
            </div>
            <div class="status-row">
              <span class="lbl">Model</span>
              <span class="val">{{ aiStatus.model || '—' }}</span>
            </div>
            <div v-if="aiStatus.queue?.pending !== undefined" class="status-row">
              <span class="lbl">Pending</span>
              <span class="val">{{ aiStatus.queue.pending || 0 }}</span>
            </div>
            <div v-if="frameStats?.total_analyzed" class="status-row">
              <span class="lbl">Analyzed</span>
              <span class="val">{{ frameStats.total_analyzed }}</span>
            </div>
            <div v-if="frameStats?.suspicious_count" class="status-row">
              <span class="lbl">Suspicious</span>
              <span class="val" style="color: var(--danger)">{{ frameStats.suspicious_count }}</span>
            </div>
          </template>
        </Card>

        <Card style="grid-column: 1 / -1">
          <template #title
            ><h3 style="margin: 0; font: inherit; color: inherit">📅 Activity — last 7 days</h3></template
          >
          <template #content>
            <ActivityChart :rows="activity" @select-date="onSelectDate" />
          </template>
        </Card>
      </div>
    </div>
  </div>
  <BatteryHistoryModal
    v-if="selectedBatteryCamera"
    :camera="selectedBatteryCamera"
    :temperature-c="selectedBatteryReading?.temperature_c"
    :temperature-f="selectedBatteryReading?.temperature_f"
    @close="selectedBatteryCamera = null"
  />
</template>

<style scoped>
.status-page {
  /* Sole child of #page-status (a `.page`, display:flex) needs an explicit
     width so it fills the tab instead of shrinking to its content's
     natural size — same fix every other page's own wrapper class already
     applies (e.g. VehiclesPage.vue's .vehicles-page). */
  width: 100%;
  min-width: 0;
}
</style>
