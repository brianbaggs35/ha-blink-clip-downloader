import { readLocal, writeLocal } from '../localStorage'
import { defineStore } from 'pinia'

const STORAGE_KEY = 'blink_nav_collapsed'
const CLOSED_SECTIONS_KEY = 'blink_nav_closed_sections'

// Expanded is the default — critical for Playwright specs, all of which
// click sidebar tabs assuming today's expanded layout with no opt-in
// needed. Only an explicit stored '1' collapses it on load.
function initialCollapsed(): boolean {
  return readLocal(STORAGE_KEY) === '1'
}

// Which menu sections are closed. None until the user closes one, so nothing
// is hidden on a first visit or after an upgrade.
function initialClosedSections(): string[] {
  return (readLocal(CLOSED_SECTIONS_KEY) ?? '').split(',').filter(Boolean)
}

export const useNavCollapsedStore = defineStore('navCollapsed', {
  state: () => ({
    collapsed: initialCollapsed(),
    closedSections: initialClosedSections(),
  }),
  actions: {
    toggle() {
      this.collapsed = !this.collapsed
      writeLocal(STORAGE_KEY, this.collapsed ? '1' : '0')
    },
    toggleSection(id: string) {
      if (this.closedSections.includes(id)) this.openSection(id)
      else this.saveClosedSections([...this.closedSections, id])
    },
    openSection(id: string) {
      this.saveClosedSections(this.closedSections.filter((closed) => closed !== id))
    },
    saveClosedSections(ids: string[]) {
      this.closedSections = ids
      writeLocal(CLOSED_SECTIONS_KEY, ids.join(','))
    },
  },
})
