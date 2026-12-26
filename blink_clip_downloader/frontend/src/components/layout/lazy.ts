import { defineAsyncComponent, type Component } from 'vue'
import LoadingIndicator from './LoadingIndicator.vue'
import PageLoadError from './PageLoadError.vue'
import './lazy.css'

/** How long a load may take before "Loading…" shows, so a quick one never flashes it. */
const LOADING_DELAY_MS = 200

/** A component whose code is fetched the first time it is shown. */
export function lazy<T extends Component>(loader: () => Promise<{ default: T }>) {
  return defineAsyncComponent({
    loader: () => loader().then((module) => module.default),
    loadingComponent: LoadingIndicator,
    errorComponent: PageLoadError,
    delay: LOADING_DELAY_MS,
  })
}
