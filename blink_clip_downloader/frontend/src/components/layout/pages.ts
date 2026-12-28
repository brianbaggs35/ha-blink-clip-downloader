// One file of code per tab, fetched the first time the tab is opened. The
// Library is not here: it is the first thing shown, and alert links need it
// mounted from the start.
import { lazy } from './lazy'

export const AiPage = lazy(() => import('../ai/AiPage.vue'))
export const AssetsPage = lazy(() => import('../assets/AssetsPage.vue'))
export const AssistantPage = lazy(() => import('../assistant/AssistantPage.vue'))
export const AutomationsPage = lazy(() => import('../automations/AutomationsPage.vue'))
export const BackupPage = lazy(() => import('../backup/BackupPage.vue'))
export const BiometricsPage = lazy(() => import('../biometrics/BiometricsPage.vue'))
export const DashboardPage = lazy(() => import('../dashboard/DashboardPage.vue'))
export const LiveViewPage = lazy(() => import('../liveview/LiveViewPage.vue'))
export const ModelsPage = lazy(() => import('../models/ModelsPage.vue'))
export const SecurityFeedPage = lazy(() => import('../securityfeed/SecurityFeedPage.vue'))
export const SecurityPage = lazy(() => import('../security/SecurityPage.vue'))
export const SettingsPage = lazy(() => import('../settings/SettingsPage.vue'))
export const StatusPage = lazy(() => import('../status/StatusPage.vue'))
export const StoragePage = lazy(() => import('../storage/StoragePage.vue'))
export const SyncModulePage = lazy(() => import('../syncmodule/SyncModulePage.vue'))
export const UsagePage = lazy(() => import('../usage/UsagePage.vue'))
export const VehiclesPage = lazy(() => import('../vehicles/VehiclesPage.vue'))
export const InsightsPage = lazy(() => import('../insights/InsightsPage.vue'))
