import { apiGet, apiPut } from './client'
import type { AiBudget, AiBudgetSettings } from './types'

export function getAiBudget(): Promise<AiBudget> {
  return apiGet('/api/ai/budget')
}

export function saveAiBudget(settings: AiBudgetSettings): Promise<AiBudget> {
  return apiPut('/api/ai/budget', settings)
}
