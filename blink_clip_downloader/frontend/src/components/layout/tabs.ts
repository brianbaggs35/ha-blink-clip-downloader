// The navigation tabs. A plain module rather than the sidebar's own
// `<script>` block: App.vue reads these as runtime values to validate a
// `?tab=` parameter, and a named export from a `.vue` file is invisible to
// static analysis (CodeQL read `TAB_NAMES` as always undefined).
import type { IconName } from '../icons/paths'

export type TabName =
  | 'library'
  | 'liveview'
  | 'securityfeed'
  | 'automations'
  | 'syncmodule'
  | 'status'
  | 'ai'
  | 'usage'
  | 'models'
  | 'security'
  | 'assistant'
  | 'vehicles'
  | 'assets'
  | 'biometrics'
  | 'storage'
  | 'backup'
  | 'settings'

export interface Tab {
  name: TabName
  label: string
  icon: IconName
}

export interface NavSection {
  id: string
  /** The heading the menu shows and collapses. A section without one is
   * always open. */
  label?: string
  tabs: Tab[]
}

/** The menu, in the order it is shown. */
export const NAV_SECTIONS: NavSection[] = [
  {
    id: 'watch',
    label: 'Watch',
    tabs: [
      { name: 'library', label: 'Library', icon: 'tab-library' },
      { name: 'liveview', label: 'Live View', icon: 'tab-liveview' },
      { name: 'securityfeed', label: 'Security Feed', icon: 'tab-securityfeed' },
    ],
  },
  {
    id: 'security',
    label: 'Security',
    tabs: [
      { name: 'security', label: 'Security Events', icon: 'tab-security' },
      { name: 'assistant', label: 'Security Assistant', icon: 'tab-assistant' },
      { name: 'vehicles', label: 'Vehicles', icon: 'tab-vehicles' },
      { name: 'assets', label: 'Assets', icon: 'tab-assets' },
      { name: 'biometrics', label: 'Biometrics', icon: 'tab-biometrics' },
    ],
  },
  {
    id: 'system',
    label: 'System',
    tabs: [
      { name: 'status', label: 'Status', icon: 'tab-status' },
      { name: 'syncmodule', label: 'Sync Module', icon: 'tab-syncmodule' },
      { name: 'automations', label: 'Automations', icon: 'tab-automations' },
    ],
  },
  {
    id: 'ai',
    label: 'Artificial Intelligence',
    tabs: [
      { name: 'ai', label: 'AI', icon: 'tab-ai' },
      { name: 'usage', label: 'AI Usage', icon: 'tab-usage' },
      { name: 'models', label: 'Models', icon: 'tab-models' },
    ],
  },
  {
    id: 'storage',
    label: 'Storage',
    tabs: [
      { name: 'storage', label: 'Storage', icon: 'tab-storage' },
      { name: 'backup', label: 'Backup & Restore', icon: 'tab-backup' },
    ],
  },
  { id: 'settings', tabs: [{ name: 'settings', label: 'Settings', icon: 'tab-settings' }] },
]

export const TABS: Tab[] = NAV_SECTIONS.flatMap((section) => section.tabs)

/** Every tab id, for validating a `?tab=` parameter without a second
 * copy of the list (see App.vue's kiosk mode). */
export const TAB_NAMES: TabName[] = TABS.map((tab) => tab.name)
