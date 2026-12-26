import { apiGet, apiPut } from './client'
import type { IncidentSettings, IncidentSettingsView, IncidentsResponse } from './types'

export interface IncidentParams {
  limit?: number
  offset?: number
  camera?: string
  severity?: string
  period?: string
}

export function getIncidents(params: IncidentParams = {}): Promise<IncidentsResponse> {
  const query = new URLSearchParams()
  if (params.limit != null) query.set('limit', String(params.limit))
  if (params.offset != null) query.set('offset', String(params.offset))
  if (params.camera) query.set('camera', params.camera)
  if (params.severity) query.set('severity', params.severity)
  if (params.period) query.set('period', params.period)
  const suffix = query.toString()
  const queryString = suffix ? `?${suffix}` : ''
  return apiGet(`/api/security/incidents${queryString}`)
}

export function getIncidentSettings(): Promise<IncidentSettingsView> {
  return apiGet('/api/settings/incidents')
}

export function saveIncidentSettings(settings: IncidentSettings): Promise<IncidentSettingsView> {
  return apiPut('/api/settings/incidents', settings)
}
