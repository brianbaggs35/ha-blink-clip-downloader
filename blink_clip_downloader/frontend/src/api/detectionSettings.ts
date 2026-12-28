import { apiGet, apiPut } from './client'

const URL = '/api/ai/detection-settings'

/** The settings in the Biometrics page's Detection settings window
 *  (detection_settings.py). */
export interface DetectionSettings {
  face_bypass_enabled: boolean
  strict_stranger_check: boolean
  min_face_sightings: number
  ignore_unclear_faces: boolean
  name_people_in_summaries: boolean
  routine_door_use: boolean
  /** 0 to 1. */
  alert_min_confidence: number
  /** 0 to 100; 0 is off. */
  risk_alert_threshold: number
}

export interface DetectionSettingsResponse {
  settings: DetectionSettings
  /** What the add-on configuration gives each setting. */
  defaults: DetectionSettings
  /** The settings changed from those. */
  changed: (keyof DetectionSettings)[]
  max_face_sightings: number
  face_recognition_enabled: boolean
  analysis_enabled: boolean
  object_detection_enabled: boolean
  /** Add-on options routine door use needs and does not have. */
  routine_door_blockers: string[]
}

export function getDetectionSettings(): Promise<DetectionSettingsResponse> {
  return apiGet<DetectionSettingsResponse>(URL)
}

export function saveDetectionSettings(changes: Partial<DetectionSettings>): Promise<DetectionSettingsResponse> {
  return apiPut<DetectionSettingsResponse>(URL, changes)
}
