import { defineStore } from 'pinia'
import type { CameraStat } from '../api/types'

/** Camera list + selected-camera filter, shared between LibraryPage (which
 *  renders the filter and reacts to it) and AppSidebar (which is always
 *  mounted, so it keeps the list current and follows a renamed camera). */
export const useLibraryStore = defineStore('library', {
  state: () => ({
    cameras: [] as CameraStat[],
    currentCamera: 'all',
  }),
  actions: {
    setCameras(cameras: CameraStat[]) {
      this.cameras = cameras
    },
    selectCamera(camera: string) {
      this.currentCamera = camera
    },
  },
})
