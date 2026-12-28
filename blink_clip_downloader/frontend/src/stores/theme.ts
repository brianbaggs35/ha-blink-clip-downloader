import { surroundingsAreDark, watchSurroundings } from '../hostTheme'
import { readLocal, removeLocal, writeLocal } from '../localStorage'
import { defineStore } from 'pinia'

const STORAGE_KEY = 'blink_theme'

// The look follows Home Assistant (or, outside it, the phone or computer)
// until the theme button picks the other one. Only that pick is stored, so
// pressing the button back to the surrounding look starts following again.
export const useThemeStore = defineStore('theme', {
  state: () => {
    const stored = readLocal(STORAGE_KEY)
    const chosen = stored === 'dark' || stored === 'light'
    return {
      chosen,
      isDark: chosen ? stored === 'dark' : surroundingsAreDark(),
    }
  },
  actions: {
    toggle() {
      this.isDark = !this.isDark
      this.chosen = this.isDark !== surroundingsAreDark()
      if (this.chosen) writeLocal(STORAGE_KEY, this.isDark ? 'dark' : 'light')
      else removeLocal(STORAGE_KEY)
    },
    /** Keeps up with the surrounding look; returns what stops it. */
    follow(): () => void {
      const catchUp = () => {
        if (!this.chosen) this.isDark = surroundingsAreDark()
      }
      catchUp()
      return watchSurroundings(catchUp)
    },
  },
})
