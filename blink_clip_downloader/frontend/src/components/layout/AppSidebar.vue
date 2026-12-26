<script setup lang="ts">
import { NAV_SECTIONS, TABS, type TabName } from './tabs'
import { readLocal, removeLocal, writeLocal } from '../../localStorage'
import { computed, onMounted, onUnmounted, ref, useTemplateRef, watch } from 'vue'
import Button from 'primevue/button'
import Dialog from 'primevue/dialog'
import Tag from 'primevue/tag'
import AppIcon from '../icons/AppIcon.vue'
import MuteIndicator from '../settings/MuteIndicator.vue'
import { useThemeStore } from '../../stores/theme'
import { useToastStore } from '../../stores/toast'
import { useConnectionStore } from '../../stores/connection'
import { useLibraryStore } from '../../stores/library'
import { useRefreshStore } from '../../stores/refresh'
import { useCapabilitiesStore } from '../../stores/capabilities'
import { useNavCollapsedStore } from '../../stores/navCollapsed'
import { useAccessStore } from '../../stores/access'
import { apiPost } from '../../api/client'
import { getCameras, getStats } from '../../api/clips'
import { listFaces } from '../../api/faces'

const activeTab = defineModel<TabName>({ required: true })
const emit = defineEmits<{ help: []; refresh: [] }>()

const theme = useThemeStore()
const access = useAccessStore()
const toast = useToastStore()
const connection = useConnectionStore()
const library = useLibraryStore()
const refresh = useRefreshStore()
const capabilities = useCapabilitiesStore()
const nav = useNavCollapsedStore()

// On a phone the sidebar is a header bar, with the tabs, cameras and the other
// buttons behind one menu button. The same width as base.css's phone layout.
const phoneQuery = window.matchMedia('(max-width: 600px)')
const isPhone = ref(phoneQuery.matches)
const menuOpen = ref(false)
const menuToggle = useTemplateRef<InstanceType<typeof Button>>('menuToggle')
// Collapsing is a sidebar affordance: a phone's menu always has its names.
const collapsed = computed(() => nav.collapsed && !isPhone.value)
const currentLabel = computed(() => TABS.find((tab) => tab.name === activeTab.value)?.label)

function onPhoneChange(event: MediaQueryListEvent) {
  isPhone.value = event.matches
  menuOpen.value = false
}

function openTab(tab: TabName) {
  activeTab.value = tab
  menuOpen.value = false
}

function closeMenuOnEscape() {
  if (!menuOpen.value) return
  menuOpen.value = false
  ;(menuToggle.value as unknown as { $el: HTMLElement }).$el.focus()
}

// The open menu covers the page, so tabbing out of it closes it.
function onFocusOut(event: FocusEvent) {
  const next = event.relatedTarget as Node | null
  if (next && !(event.currentTarget as HTMLElement).contains(next)) menuOpen.value = false
}

function showHelp() {
  menuOpen.value = false
  emit('help')
}

function openAbout() {
  menuOpen.value = false
  showAbout.value = true
}

// Biometrics is the one tab that's entirely unusable when face recognition
// can't run (a Raspberry Pi 4's Cortex-A72 CPU, missing dependencies, ...)
// — hiding it avoids sending someone into a tab where every action would
// just fail. Defaults to visible (null = "not checked yet") rather than
// flashing hidden-then-shown once the check completes.
const visibleSections = computed(() =>
  NAV_SECTIONS.map((section) => ({
    ...section,
    tabs:
      capabilities.faceRecognitionAvailable === false
        ? section.tabs.filter((tab) => tab.name !== 'biometrics')
        : section.tabs,
    current: section.tabs.some((tab) => tab.name === activeTab.value),
    // The icon-only sidebar has no headings to open a section with, so it
    // shows every tab.
    open: collapsed.value || !section.label || !nav.closedSections.includes(section.id),
  })),
)

// A tab opened from elsewhere in the app (a link, a chart) must not stay
// hidden in a closed section.
watch(activeTab, (name) => {
  const section = NAV_SECTIONS.find((candidate) => candidate.tabs.some((tab) => tab.name === name))
  if (section) nav.openSection(section.id)
})

async function pollFaceRecognitionAvailable() {
  try {
    const r = await listFaces()
    capabilities.setFaceRecognitionAvailable(r.available)
  } catch {
    // Transient — leave the tab visible rather than hide it on a single
    // dropped request; the tab's own load() will surface a real error.
  }
}

// Narrow race: the check above resolves after the user has already
// clicked into Biometrics (slow network, or clicked before the initial
// fetch settled). Without this, the tab would vanish from the nav but the
// page would stay stuck showing it, with no visible way back.
watch(
  () => capabilities.faceRecognitionAvailable,
  (available) => {
    if (available === false && activeTab.value === 'biometrics') {
      activeTab.value = 'library'
    }
  },
)

const notifSupported = 'Notification' in window
const notifEnabled = ref(readLocal('blink_notif') === '1')

async function toggleNotifications() {
  if (!notifEnabled.value) {
    const perm = await Notification.requestPermission()
    if (perm === 'granted') {
      notifEnabled.value = true
      writeLocal('blink_notif', '1')
      toast.show('Browser notifications enabled 🔔')
    } else {
      toast.show('Notification permission denied', true)
    }
  } else {
    notifEnabled.value = false
    removeLocal('blink_notif')
    toast.show('Notifications disabled')
  }
}

const showAbout = ref(false)
const REPO_URL = 'https://github.com/brianbaggs35/ha-blink-clip-downloader'
const BLINKPY_URL = 'https://github.com/fronzbot/blinkpy'

const connSeverity = computed(() => {
  if (connection.connected === null) return 'secondary'
  return connection.connected ? 'success' : 'danger'
})
const connLabel = computed(() => {
  if (connection.connected === null) return 'Unknown'
  return connection.connected ? 'Connected' : 'Disconnected'
})
const connIcon = computed(() => {
  if (connection.connected === null) return 'pi pi-question-circle'
  return connection.connected ? 'pi pi-wifi' : 'pi pi-times-circle'
})

const cameraTotal = computed(() => library.cameras.reduce((sum, c) => sum + (c.total || 0), 0))

// The camera list is a Library filter shortcut, but it's shown in the
// persistent sidebar (like Sync/Refresh/the connection badge) rather than
// gated to the Library tab, so clicking one from elsewhere must switch
// there too — otherwise the click has no visible effect at all.
function selectCamera(camera: string) {
  library.selectCamera(camera)
  openTab('library')
}

const syncing = ref(false)
async function sync() {
  syncing.value = true
  try {
    await apiPost('/api/download-now')
    toast.show('Download triggered — clips appear shortly')
    setTimeout(() => refresh.bump(), 10000)
  } catch {
    toast.show('Sync failed', true)
  } finally {
    setTimeout(() => {
      syncing.value = false
    }, 3000)
  }
}

function onRefreshClick() {
  refresh.bump()
  emit('refresh')
}

// The Connected/Disconnected badge previously only updated as a side effect
// of Library's or Status's own /api/stats polling — if neither tab had ever
// been mounted yet (e.g. the app opened straight to AI while Blink auth was
// still connecting), the badge stayed stuck at whatever it started as until
// the user happened to visit one of those two tabs, or reloaded the page.
// AppSidebar is the one thing that's always mounted for the app's whole
// lifetime, so it's the right place to own this independently.
const CONNECTION_POLL_INTERVAL_MS = 10000
let connectionPollTimer: ReturnType<typeof setInterval> | undefined
let cameraPollTimer: ReturnType<typeof setInterval> | undefined
let cameraSignature = ''
let cameraListInitialized = false
let cameraPollSeq = 0

async function pollConnection() {
  try {
    const s = await getStats()
    if (typeof s.connected === 'boolean') connection.setConnected(s.connected)
  } catch {
    // Transient — leave the badge at its last known state rather than
    // flipping it to Unknown on a single dropped poll.
  }
}

async function pollCameras() {
  const seq = ++cameraPollSeq
  try {
    const cameras = await getCameras()
    if (seq !== cameraPollSeq) return
    const previousCameras = library.cameras
    const signature = cameras
      // Deliberately case-sensitive: a rename that changes only casing
      // ("front door" -> "Front Door") is still a real rename that the
      // backend fully migrates, so this must stay sensitive to it. Only
      // `total` (which churns on every download and isn't a topology
      // change) is excluded from the signature.
      .map((camera) => camera.camera)
      .sort((a, b) => a.localeCompare(b))
      .join('\u0001')
    const changed = cameraListInitialized && signature !== cameraSignature
    if (library.currentCamera !== 'all' && !cameras.some((camera) => camera.camera === library.currentCamera)) {
      const additions = cameras.filter(
        (camera) => !previousCameras.some((previous) => previous.camera === camera.camera),
      )
      library.selectCamera(additions.length === 1 ? additions[0].camera : 'all')
    }
    library.setCameras(cameras)
    cameraSignature = signature
    cameraListInitialized = true
    if (changed) refresh.bump()
  } catch {
    // Transient — leave the camera navigation at its last known state.
  }
}

onMounted(() => {
  phoneQuery.addEventListener('change', onPhoneChange)
  void access.load()
  void pollConnection()
  void pollCameras()
  void pollFaceRecognitionAvailable()
  connectionPollTimer = setInterval(pollConnection, CONNECTION_POLL_INTERVAL_MS)
  cameraPollTimer = setInterval(pollCameras, CONNECTION_POLL_INTERVAL_MS)
})
onUnmounted(() => {
  phoneQuery.removeEventListener('change', onPhoneChange)
  // Both timers are always assigned synchronously inside onMounted before
  // any unmount can occur, so the falsy branch here is unreachable -- kept
  // only as a defensive guard against a future refactor that might change
  // that ordering.
  /* v8 ignore next */
  /* istanbul ignore next -- see v8-ignore comment above; same dead branch */
  if (connectionPollTimer) clearInterval(connectionPollTimer)
  /* v8 ignore next */
  /* istanbul ignore next -- see v8-ignore comment above; same dead branch */
  if (cameraPollTimer) clearInterval(cameraPollTimer)
})
</script>

<template>
  <nav
    class="app-nav"
    :class="{ collapsed, 'menu-open': menuOpen }"
    @keydown.esc="closeMenuOnEscape"
    @focusout="onFocusOut"
  >
    <div class="app-nav-brand">
      <span class="app-nav-brand-mark"><AppIcon name="brand" /></span>
      <span v-if="!collapsed" class="app-nav-brand-text">Blink <strong>Clips</strong></span>
      <span class="app-nav-current">{{ currentLabel }}</span>
    </div>

    <Button
      ref="menuToggle"
      text
      rounded
      severity="secondary"
      class="app-nav-menu-toggle"
      :icon="menuOpen ? 'pi pi-times' : 'pi pi-bars'"
      :title="menuOpen ? 'Close menu' : 'Menu'"
      :aria-label="menuOpen ? 'Close menu' : 'Menu'"
      :aria-expanded="menuOpen"
      @click="menuOpen = !menuOpen"
    />

    <MuteIndicator :compact="collapsed" @open="openTab('settings')" />

    <div class="app-nav-tabs">
      <div v-for="section in visibleSections" :key="section.id" class="app-nav-group" :data-section="section.id">
        <button
          v-if="section.label && !collapsed"
          type="button"
          class="app-nav-group-toggle"
          :class="{ current: section.current && !section.open }"
          :aria-expanded="section.open"
          :aria-controls="`nav-section-${section.id}`"
          @click="nav.toggleSection(section.id)"
        >
          <span>{{ section.label }}</span>
          <i class="pi pi-chevron-down" aria-hidden="true" />
        </button>
        <div v-show="section.open" :id="`nav-section-${section.id}`" class="app-nav-group-tabs">
          <button
            v-for="tab in section.tabs"
            :key="tab.name"
            type="button"
            class="app-nav-tab"
            :class="{ active: activeTab === tab.name }"
            :data-tab="tab.name"
            :title="collapsed ? tab.label : undefined"
            :aria-label="collapsed ? tab.label : undefined"
            @click="openTab(tab.name)"
          >
            <AppIcon :name="tab.icon" />
            <span v-if="!collapsed">{{ tab.label }}</span>
          </button>
        </div>
      </div>
    </div>

    <template v-if="!collapsed && library.cameras.length">
      <div class="app-nav-section-label">Cameras</div>
      <div class="app-nav-cameras">
        <button
          type="button"
          class="app-nav-cam"
          :class="{ active: activeTab === 'library' && library.currentCamera === 'all' }"
          data-camera="all"
          @click="selectCamera('all')"
        >
          <span>All Cameras</span>
          <span class="app-nav-cam-count">{{ cameraTotal }}</span>
        </button>
        <button
          v-for="cam in library.cameras"
          :key="cam.camera"
          type="button"
          class="app-nav-cam"
          :class="{ active: activeTab === 'library' && library.currentCamera === cam.camera }"
          :data-camera="cam.camera"
          @click="selectCamera(cam.camera)"
        >
          <span>{{ cam.camera }}</span>
          <span class="app-nav-cam-count">{{ cam.total || 0 }}</span>
        </button>
      </div>
    </template>

    <div class="app-nav-spacer" />

    <div class="app-nav-utility">
      <Tag
        v-if="!collapsed && !isPhone"
        :severity="connSeverity"
        :value="connLabel"
        :icon="connIcon"
        rounded
        class="app-nav-conn-tag"
      />
      <!-- <output>, not a span carrying role="status": it is the element
           that natively means "a live result", so assistive tech announces
           a connection change without depending on the role mapping. -->
      <output v-else class="app-nav-conn-dot" :class="connSeverity" :title="connLabel" :aria-label="connLabel" />
      <div class="app-nav-icon-row">
        <Button
          text
          rounded
          size="small"
          severity="secondary"
          class="app-nav-collapse"
          :title="nav.collapsed ? 'Expand sidebar' : 'Collapse sidebar'"
          :aria-label="nav.collapsed ? 'Expand sidebar' : 'Collapse sidebar'"
          data-testid="nav-collapse-toggle"
          @click="nav.toggle()"
        >
          <template #icon><AppIcon :name="nav.collapsed ? 'nav-expand' : 'nav-collapse'" /></template>
        </Button>
        <Button
          text
          rounded
          size="small"
          severity="secondary"
          title="Toggle dark/light theme"
          :label="isPhone ? (theme.isDark ? 'Light theme' : 'Dark theme') : undefined"
          :aria-label="theme.isDark ? 'Switch to light theme' : 'Switch to dark theme'"
          @click="theme.toggle()"
        >
          <template #icon><AppIcon :name="theme.isDark ? 'theme-dark' : 'theme-light'" /></template>
        </Button>
        <Button
          text
          rounded
          size="small"
          severity="secondary"
          title="Keyboard shortcuts (?)"
          aria-label="Keyboard shortcuts"
          :label="isPhone ? 'Shortcuts' : undefined"
          @click="showHelp"
        >
          <template #icon><AppIcon name="help" /></template>
        </Button>
        <Button
          v-if="notifSupported"
          text
          rounded
          size="small"
          severity="secondary"
          :title="notifEnabled ? 'Notifications ON (click to disable)' : 'Enable browser notifications'"
          :aria-label="notifEnabled ? 'Notifications on' : 'Enable browser notifications'"
          :label="isPhone ? 'Notifications' : undefined"
          @click="toggleNotifications"
        >
          <template #icon><AppIcon :name="notifEnabled ? 'notif-on' : 'notif-off'" /></template>
        </Button>
        <Button
          text
          rounded
          size="small"
          severity="secondary"
          icon="pi pi-info-circle"
          title="About this app"
          aria-label="About this app"
          :label="isPhone ? 'About' : undefined"
          @click="openAbout"
        />
        <Button
          v-if="access.signedIn"
          text
          rounded
          size="small"
          severity="secondary"
          :title="`Sign out (${access.user})`"
          :aria-label="`Sign out ${access.user}`"
          data-testid="sign-out"
          :label="isPhone ? 'Sign out' : undefined"
          @click="access.signOut()"
        >
          <template #icon><AppIcon name="sign-out" /></template>
        </Button>
      </div>
      <div class="app-nav-action-row">
        <Button
          size="small"
          severity="secondary"
          outlined
          :label="collapsed ? undefined : 'Refresh'"
          title="Refresh"
          @click="onRefreshClick"
        >
          <template #icon><AppIcon name="refresh" /></template>
        </Button>
        <Button
          size="small"
          :label="collapsed ? undefined : syncing ? 'Syncing…' : 'Sync'"
          title="Sync"
          :disabled="syncing"
          @click="sync"
        >
          <template #icon><AppIcon name="sync" /></template>
        </Button>
      </div>
    </div>

    <Dialog
      v-model:visible="showAbout"
      modal
      dismissable-mask
      header="About Blink Clips 6.3.0"
      :style="{ width: '26rem' }"
      :draggable="false"
    >
      <p class="m-0">Built by Brian Baggs.</p>
      <p>
        <a :href="REPO_URL" target="_blank" rel="noopener">{{ REPO_URL }}</a>
      </p>
      <p class="m-0">
        Built on <a :href="BLINKPY_URL" target="_blank" rel="noopener">blinkpy</a>, an open-source Blink camera API
        client.
      </p>
    </Dialog>
  </nav>
</template>
