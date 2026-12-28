// The clip viewer brings the video player with it, the largest thing the
// Library would otherwise load before showing anything. So it is fetched just
// after.
import { lazy } from '../layout/lazy'

export const LazyClipModal = lazy(() => import('./ClipModal.vue'))
