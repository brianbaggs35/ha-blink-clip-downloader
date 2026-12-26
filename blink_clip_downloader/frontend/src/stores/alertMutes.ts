import { defineStore } from 'pinia'
import { getAlertMutes, setAlertMute } from '../api/alertRules'
import type { AlertMute } from '../api/types'

// A read that was started before a later answer arrived is out of date.
let answerSeq = 0

/** The running alert mutes: shared by the sidebar, which shows that alerts are
 *  muted whatever tab is open, and the Settings tab, which sets them. */
export const useAlertMutesStore = defineStore('alertMutes', {
  state: () => ({ mutes: [] as AlertMute[] }),
  actions: {
    async load() {
      const seq = ++answerSeq
      try {
        const { mutes } = await getAlertMutes()
        if (seq === answerSeq) this.mutes = mutes ?? []
      } catch {
        // Keeps the last known answer; the next poll asks again.
      }
    },
    /** Takes a list the add-on has just answered with. */
    replace(mutes: AlertMute[]) {
      answerSeq++
      this.mutes = mutes
    },
    /** Mutes or (with 0) unmutes; rejects when the add-on did not keep it. */
    async set(camera: string, minutes: number) {
      const { mutes } = await setAlertMute(camera, minutes)
      this.replace(mutes)
    },
  },
})
