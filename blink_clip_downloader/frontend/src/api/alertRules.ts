import { apiGet, apiPut } from './client'
import type { AlertMute, AlertRuleSet, AlertRulesView } from './types'

export function getAlertRules(): Promise<AlertRulesView> {
  return apiGet('/api/settings/alert-rules')
}

export function saveAlertRules(rules: AlertRuleSet): Promise<AlertRulesView> {
  return apiPut('/api/settings/alert-rules', rules)
}

export function getAlertMutes(): Promise<{ mutes: AlertMute[] }> {
  return apiGet('/api/settings/alert-mutes')
}

/** Mutes *camera* ('' for every camera) for *minutes*; 0 unmutes it. */
export function setAlertMute(camera: string, minutes: number): Promise<{ mutes: AlertMute[] }> {
  return apiPut('/api/settings/alert-mutes', { camera, minutes })
}
