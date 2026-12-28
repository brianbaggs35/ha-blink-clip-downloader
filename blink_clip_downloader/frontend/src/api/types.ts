// Hand-written types mirroring the aiohttp backend's JSON payloads (see
// media_server/'s route handlers). No OpenAPI/pydantic schema exists to
// generate these from — aiohttp has no schema layer in this project — so
// this file is the single source of truth on the frontend side and must be
// kept in sync by hand as each tab is ported.

export type TwoFAState = 'connected' | 'needs_2fa' | 'error' | 'disconnected'

export interface AuthStatus {
  state: TwoFAState
  message?: string
  two_fa_result_seq?: number
  two_fa_result_ok?: boolean
  // Counts the prompts for a code, so a new one can be told from the last.
  two_fa_prompt?: number
}

// ---------------------------------------------------------------------
// Clips / cameras / library stats
// ---------------------------------------------------------------------

export interface ClipListItem {
  id: string
  camera: string
  file_path: string
  timestamp: string
  size_bytes: number
  duration: number
  source: string
  network_id: number
  starred: boolean
  tags: string[]
  /** What the user wrote on this clip; '' for none. */
  note: string
  downloaded_at: string
  archived: boolean
  archive_path: string
  gdrive_backed_up: boolean
  gdrive_file_id: string
  gdrive_uploaded_at: string
  notified: boolean
  face_recognized: boolean
  /** Why a search found this clip: text in order, `hit` marking a matched word. */
  search_snippet?: SnippetPart[]
}

export interface SnippetPart {
  text: string
  hit: boolean
}

export type ClipDetail = Omit<ClipListItem, 'notified' | 'face_recognized' | 'search_snippet'>

export interface CameraStat {
  camera: string
  total: number
  size_bytes: number
  today: number
  this_week: number
  last_seen: string
}

export interface DiskStats {
  used_bytes: number
  used_mb: number
  free_bytes: number
  free_gb: number
  total_bytes: number
  total_gb: number
  quota_bytes: number
  quota_gb: number
}

// Clips the downloader is still owed, from the latest poll (tracker.py).
export interface DownloadRetries {
  // Failed in the latest poll; asked for again on the next one.
  retrying: number
  // Kept failing for over 6 hours and stopped being asked for, last 7 days.
  given_up: number
  // Whole hours Blink has listed no clip for, once that passes 12; else null.
  quiet_hours?: number | null
}

export interface LibraryStats {
  total_count: number
  starred_count: number
  archived_count: number
  total_size_bytes: number
  today_count: number
  yesterday_count: number
  week_count: number
  recognized_count: number
  /** Timestamp of the newest clip the Library can list; empty when there is none. */
  newest_clip_at?: string
  disk?: DiskStats
  connected?: boolean
  account_id?: string
  last_download?: string
  next_poll?: string
  download_retries?: DownloadRetries
  [key: string]: unknown
}

export interface ActivityRow {
  date: string
  hour: number
  count: number
}

// ---------------------------------------------------------------------
// AI status / queue / analysis
// ---------------------------------------------------------------------

export type AiProvider =
  | 'ollama'
  | 'ollama_cloud'
  | 'moondream_cloud'
  | 'moondream_local'
  | 'anthropic'
  | 'openai'
  | 'huggingface'
  | 'replicate'

export interface QueueStatus {
  schedule_start: string | null
  schedule_end: string | null
  in_schedule: boolean
  min_confidence: number
  pending: number
  processing: number
  completed: number
  failed: number
  /** Older clips the backlog limit left out of automatic analysis. */
  skipped?: number
  /** When the longest-waiting pending clip was recorded. */
  oldest_pending?: string | null
}

export interface AnalysisStats {
  total_analyzed: number
  suspicious_count: number
  total_frames_analyzed: number
  frames_analyzed_today: number
  last_analysis: string | null
}

// One currently-failed analysis_queue row -- powers the AI tab's Queue
// Status "Failed" modal (AnalysisFailuresModal.vue). Mirrors
// GDriveFailedUpload below; clip_path is fetched but, like that type,
// deliberately not surfaced in the modal itself. error_message is the full
// error (up to 4000 characters): the modal shows one line of it in the list
// and the whole text in an ErrorDetailDialog.
export interface AnalysisFailure {
  clip_id: string
  camera: string
  clip_path: string
  error_message: string
  completed_at: string
  retry_count: number
}

// POST /api/ai/queue/retry: how many failed analyses went back into the queue,
// and how many could not because their video is no longer on disk.
export interface AnalysisRetryResult {
  retried: number
  missing: number
}

export interface AiStatus {
  enabled: boolean
  prompt_debug_enabled: boolean
  ai_online?: boolean
  provider?: AiProvider
  model?: string
  car_protection_active?: boolean
  /** False on a CPU that can't safely run PyTorch (e.g. Raspberry Pi 4's
   *  Cortex-A72) — gates the enhanced-detection pipeline and local face
   *  recognition. See vision/runtime.py's torch_cpu_compatible(). Undefined only
   *  when AI analysis itself is off (enabled: false). */
  torch_cpu_compatible?: boolean
  /** True when object detection runs on Hugging Face's servers
   *  (ai_vision_backend), i.e. sampled clip frames are uploaded for it. */
  remote_vision?: boolean
  /** The optional vision stages (object detection, face recognition) whose
   *  models something has already tried to load, and how each went. */
  vision_stages?: StageHealthReport[]
  moondream_installed?: boolean
  moondream_arch_supported?: boolean
  escalation_provider?: AiProvider
  escalation_model?: string
  escalation_online?: boolean
  smtp_configured: boolean
  queue?: QueueStatus
  analysis_stats: AnalysisStats
}

export interface AnalysisResultDict {
  id?: number
  clip_id: string
  camera: string
  model: string
  response_text: string
  is_suspicious: boolean
  confidence: number
  summary: string
  frame_count: number
  analysis_duration: number
  analyzed_at: string
  tokens_prompt: number
  tokens_completion: number
  anomaly_score: number
  escalation_model: string
  escalation_tokens_prompt: number
  escalation_tokens_completion: number
  escalation_provider: string
  prompt_text?: string
  face_bypass_applied: boolean
  face_bypass_names: string
  /** What recognition counted in this clip and why it did or did not count as
   *  recognized (face_outcomes.py). Counts and a code, never who. Absent or
   *  empty on an analysis recognition examined nothing for, and on every one
   *  written before 6.1.1. */
  faces_seen?: number
  faces_matched?: number
  faces_unclear?: number
  face_outcome?: string
  detected_objects?: DetectedObjectSummary[]
  audio_labels?: AudioLabel[]
  // Deterministic security assessment (see blink_downloader/security).
  // Zero/absent when the security layer produced nothing for this clip —
  // the optional object-detection pipeline is off, or nothing relevant was
  // detected.
  risk_score?: number
  severity?: SecuritySeverity
  event_type?: string
  evidence_quality?: number
  risk_override_applied?: boolean
  /** The model flagged the clip, and the backend cleared it because the whole
   *  clip was one person's brief trip through a marked door
   *  (`ai_routine_door_use_enabled`; security/routine.py). */
  routine_visit_applied?: boolean
  security_events?: SecurityEventRow[]
}

/** One detected box, normalized to 0-1 of the frame it came from so it
 *  overlays correctly at any player size. */
export interface DetectedBox {
  label: string
  confidence: number
  track_id: number | null
  offset_seconds: number
  box: [number, number, number, number]
}

export interface DetectedBoxesResponse {
  objects: DetectedBox[]
}

/** Ascending order — the same four bands the backend scores into. */
export type SecuritySeverity = 'routine' | 'noteworthy' | 'suspicious' | 'critical'

export const SECURITY_SEVERITIES: SecuritySeverity[] = ['routine', 'noteworthy', 'suspicious', 'critical']

/** One structured thing the deterministic layer believes happened.
 *
 * `confidence` is how sure the *detector* is given the evidence it had;
 * `evidence_quality` is how good that evidence was in the first place. They
 * are deliberately separate — see the backend's evidence.py. */
export interface SecurityEventRow {
  id: number
  clip_id: string
  camera: string
  event_type: string
  severity: SecuritySeverity
  confidence: number
  risk_score: number
  evidence_quality: number
  detail: string
  subject_label: string
  track_id: number | null
  asset_name: string
  asset_type: string
  start_offset: number
  end_offset: number
  evidence: Record<string, unknown>
  created_at: string
}

/** A timeline row: one clip, represented by its most severe event. */
export type SecurityTimelineRow = SecurityEventRow & {
  clip_timestamp: string
  file_path: string
  starred: boolean
  archived: boolean
  /** The AI model's own verdict on the same clip, from its most recent
   *  analysis — null when the clip has no analysis row at all. Shown beside
   *  the code-computed risk so agreement (and disagreement) between the two
   *  is visible without opening the clip. */
  ai_suspicious: boolean | null
  ai_confidence: number | null
  ai_summary: string | null
  risk_override_applied: boolean | null
  /** A local rule, not the model, decided the stored verdict: the face bypass
   *  or routine door use cleared a flag the model raised. Without them a
   *  cleared clip would read as the model having seen nothing unusual. */
  face_bypass_applied: boolean | null
  routine_visit_applied: boolean | null
}

export interface SecurityTimelineResponse {
  events: SecurityTimelineRow[]
  total: number
}

export interface SecurityStats {
  by_severity: Partial<Record<SecuritySeverity, number>>
  total: number
  days: number
}

/** What a camera has learned about where its protected vehicle sits. */
export interface VehicleSignatureInfo {
  camera: string
  learned: boolean
  established?: boolean
  sample_count: number
  box?: number[]
}

// One sound the optional audio stage recognized (see vision/audio.py,
// ai_audio_analysis_enabled) — absent/empty unless that stage was on and
// heard something security-relevant. Never a transcript: these are sound
// classes, and speech is never read.
export interface AudioLabel {
  label: string
  /** The classifier's own confidence, 0-1. Independent per sound rather
   *  than a share of one budget, so several can be high at once. */
  score: number
}

// One label's aggregate from the optional computer-vision object-detection
// stage (see vision/detection.py's ObjectDetector, ai_enhanced_detection_enabled) —
// absent/empty unless that pipeline was on and found something.
export interface DetectedObjectSummary {
  label: string
  /** How many distinct ones appeared in the clip, by the tracker's own
   *  identities — not how many boxes were stored. The detector runs over
   *  every sampled frame, so one parked car contributes a box per frame;
   *  counting those is what reported three cars as "33". See database.py's
   *  own note for the accuracy this rests on. */
  count: number
  /** The raw box total behind that count, kept as supporting detail.
   *  Optional: a result stored by an older build has no such field. */
  detections?: number
  max_confidence: number
}

export type SuspiciousClip = AnalysisResultDict & {
  file_path: string
  clip_timestamp: string
  duration: number
  size_bytes: number
}

export type SuspiciousPeriod = 'today' | 'yesterday' | 'week' | 'month'

export interface SuspiciousClipsResponse {
  items: SuspiciousClip[]
  total: number
}

// ---------------------------------------------------------------------
// AI usage / cost tracking
// ---------------------------------------------------------------------

export type AiBudgetAtLimit = 'warn' | 'pause'

export interface AiBudgetSettings {
  /** US dollars a month; 0 is no budget. */
  monthly_usd: number
  at_limit: AiBudgetAtLimit
}

/** `GET /api/ai/budget`. Only `enabled` is present when AI is off. */
export interface AiBudget extends AiBudgetSettings {
  enabled: boolean
  month: string
  month_name: string
  /** The local date the next month starts, `YYYY-MM-DD`. */
  resets_on: string
  spent_usd: number
  level: 'off' | 'ok' | 'warning' | 'limit'
  /** Automatic analysis is paused. */
  paused: boolean
  /** Only the second (escalation) model is paused. */
  escalation_paused: boolean
  waiting: number
  /** Whether any configured model is billed. */
  paid: boolean
  can_budget: boolean
  unpriced_models: string[]
}

export interface TokenUsageModelRow {
  model: string
  provider?: string
  analyses: number
  tokens_prompt: number
  tokens_completion: number
  escalated: boolean
  /** A Security Assistant row: `analyses` counts questions, not clips. */
  assistant?: boolean
  /** Billed for analyses that failed: `analyses` counts attempts, not clips. */
  failed?: boolean
  cost: number | null
}

export interface DailyUsageWire {
  day: string
  analyses: number
  tokens_prompt: number
  tokens_completion: number
  tokens_total: number
  cost: number | null
}

/** One weekly (``2026-W07``) or monthly (``2026-02``) usage bucket. Same
 *  shape as DailyUsageWire but keyed by a generic `period`, since the label
 *  differs per granularity. */
export interface PeriodUsageWire {
  period: string
  analyses: number
  tokens_prompt: number
  tokens_completion: number
  tokens_total: number
  cost: number | null
}

/** Weekly and monthly rollups, served from their own endpoint so the
 *  10s-polled /api/ai/usage payload never pays for a year-wide aggregate. */
export interface AiUsagePeriods {
  weekly: PeriodUsageWire[]
  monthly: PeriodUsageWire[]
}

export interface AiUsage {
  enabled: boolean
  provider?: AiProvider
  model?: string
  cost_per_1m_input?: number
  cost_per_1m_output?: number
  /** Frames sent for a clip of 30 seconds or less, and for a longer one. */
  frames_per_clip?: { short: number; long: number }
  total_analyses: number
  total_tokens_prompt: number
  total_tokens_completion: number
  total_tokens: number
  total_escalations: number
  total_escalation_tokens: number
  /** The Security Assistant's own share of the totals above. */
  assistant?: AssistantUsage
  by_model: TokenUsageModelRow[]
  total_estimated_cost: number | null
  daily: DailyUsageWire[]
  /** The days the charts cover, oldest first, and analyses per camera on them. */
  chart_days?: string[]
  daily_cameras?: DailyCameraAnalysesWire[]
}

export interface DailyCameraAnalysesWire {
  day: string
  camera: string
  analyses: number
}

export interface AssistantUsage {
  questions: number
  tokens_prompt: number
  tokens_completion: number
  tokens_total: number
  cost: number | null
}

// ---------------------------------------------------------------------
// Moondream local install
// ---------------------------------------------------------------------

export type MoondreamInstallStatus = 'idle' | 'installing' | 'installed' | 'failed' | 'unsupported'

export interface MoondreamInstallState {
  status: MoondreamInstallStatus
  log?: string
}

export interface MoondreamInstallStatusResponse {
  installed: boolean
  arch_supported: boolean
  install_state: MoondreamInstallState
}

// ---------------------------------------------------------------------
// AI models
// ---------------------------------------------------------------------

export interface AiModelEntry {
  name: string
  id?: string
  display_name?: string
  description?: string
  size?: number
  recommended?: boolean
  /** Estimated $ per 1M tokens, for the providers that publish prices
   *  (Hugging Face); null when nothing in the catalog prices the model. */
  pricing?: { input: number; output: number } | null
  [key: string]: unknown
}

export interface AiModelsResponse {
  enabled: boolean
  models: AiModelEntry[]
}

// ---------------------------------------------------------------------
// Camera configs (AI tab)
// ---------------------------------------------------------------------

export interface CarZoneRect {
  shape: 'rect'
  x_min: number
  y_min: number
  x_max: number
  y_max: number
}

export interface CarZonePolygon {
  shape: 'polygon'
  points: [number, number][]
}

export type CarZone = CarZoneRect | CarZonePolygon

// ---------------------------------------------------------------------
// Assets tab (media_server/assets.py, protected_assets.py)
// ---------------------------------------------------------------------

/** The kinds of thing that can be marked — protected_assets.MARKABLE_TYPES. */
export type AssetType =
  'door' | 'window' | 'garage' | 'gate' | 'package_area' | 'mailbox' | 'bicycle' | 'equipment' | 'other'

/** A marked zone, normalized 0-1 — the same two shapes a car zone has. */
export type AssetZone = CarZoneRect | CarZonePolygon

export interface ProtectedAsset {
  id: string
  camera: string
  name: string
  asset_type: AssetType
  description: string
  zone: AssetZone
  enabled: boolean
  created_at: string
  updated_at: string
}

export interface AssetLimits {
  per_camera: number
  name: number
  description: number
}

export interface AssetsResponse {
  assets: ProtectedAsset[]
  limits: AssetLimits
  /** Whether an AI provider is analysing clips at all. */
  analysis_enabled: boolean
  /** Whether object detection and the security layer run, which the
   * per-asset checks (entering, handling, disturbed) need. */
  detection_enabled: boolean
}

export interface AssetDraft {
  name: string
  asset_type: AssetType
  description: string
  zone: AssetZone
}

export interface AssetActivity {
  camera: string
  asset_name: string
  clips: number
  last_seen: string
  top_severity: 'routine' | 'noteworthy' | 'suspicious' | 'critical'
}

export interface CameraConfig {
  camera: string
  description: string
  custom_prompt: string
  is_car_camera: boolean
  car_zone: CarZone | null
  /** Missing on camera_configs.json entries created before v5.4.7; defaults to true. */
  auto_analyze?: boolean
}

// ---------------------------------------------------------------------
// Feedback / adaptive learning
// ---------------------------------------------------------------------

export interface FeedbackStats {
  total: number
  correct: number
  incorrect: number
  false_positive: number
  false_negative: number
}

export interface Feedback {
  id: number
  clip_id: string
  camera: string
  analysis_result_id: number | null
  original_suspicious: boolean
  original_confidence: number
  correct: boolean
  correction_note: string
  corrected_suspicious: boolean | null
  created_at: string
  trained_at: string
}

export interface FeedbackSubmission {
  correct: boolean
  correction_note?: string
  corrected_suspicious?: boolean | null
}

// ---------------------------------------------------------------------
// Face recognition
// ---------------------------------------------------------------------

/** What review_enrollments (face_enrollment.py) found wrong with a photo. */
export interface FacePhotoWarning {
  /** Resembles none of the person's other photos — probably someone else. */
  unlike_others: boolean
  /** Another person this photo would be recognized as, or ''. */
  also_matches: string
}

/** One enrolled photo; a person is every photo sharing a name. */
export interface FaceEnrollment {
  id: number
  name: string
  created_at: string
  // Whether this person counts toward the suspicious-flag bypass (see
  // analyzer/base.py's _face_bypass_applies) — a recognized-but-not-approved
  // enrollment is labeled but never suppresses an alert on its own.
  approved: boolean
  /** False for a photo enrolled before 6.0.7, which stored no image. */
  has_thumbnail: boolean
  /** Width of the clip frame it was captured from; null for an uploaded
   *  photo, or one enrolled before 6.0.7. */
  frame_width: number | null
  /** Camera whose clip it came from; null for an uploaded photo, or one
   *  enrolled before 6.0.7. */
  camera: string | null
  /** True when another backend's model made this photo's embedding: it cannot
   *  be compared with the running one's, so it is kept but not used. */
  other_backend?: boolean
  warning: FacePhotoWarning | null
}

/** Whether one optional vision stage's model loaded (`StageHealth` on the
 *  server). A stage nothing has asked to load yet has no report at all. */
export interface StageHealthReport {
  /** The stage's name, e.g. "face recognition". */
  stage: string
  state: 'ready' | 'failed'
  /** Why it failed, one line; empty when ready. */
  detail: string
  /** True when waiting cannot fix it (a missing package, an unsupported CPU). */
  permanent: boolean
  /** Whole seconds until the next load attempt; null when ready or permanent. */
  retry_in: number | null
}

export interface FacesResponse {
  available: boolean
  /** ai_face_recognition_enabled. */
  recognition_enabled: boolean
  /** Whether AI analysis is configured — recognition runs inside it. */
  analysis_enabled: boolean
  /** The width recognition matches faces at (ai_face_recognition_resolution). */
  frame_width: number
  /** Which models find and compare faces (ai_face_recognition_backend). */
  backend?: 'facenet' | 'opencv'
  /** False for a backend whose thresholds were never measured on camera
   *  footage (the opt-in OpenCV one). */
  backend_measured?: boolean
  /** True when object detection runs on Hugging Face, so the clip frames
   *  (which can contain faces) are uploaded — enrollment data never is. */
  remote_vision?: boolean
  /** Whether the recognition models loaded; null until something asked for them. */
  models?: StageHealthReport | null
  faces: FaceEnrollment[]
}

/** A face a scan found, held server-side until it is enrolled or expires. */
export interface FaceCandidate {
  id: string
  /** data: URL of a small crop of the face. */
  thumbnail: string
  /** 0-1: sharpness, size and how squarely it faces the camera. */
  quality: number
  width: number
  /** Seconds into the clip; null for an uploaded photo. */
  time: number | null
  /** Who clip analysis would already recognize this face as. */
  match: FaceMatch | null
}

export interface FaceMatch {
  name: string
  similarity: number
}

// "Nothing usable found" and "couldn't read this" come back as 200s with an
// `error` field — expected outcomes the UI reports itself.
export interface FaceDetectResult {
  faces: FaceCandidate[]
  error?: string
}

export interface FaceScanResult extends FaceDetectResult {
  clip_id: string
  frames_scanned: number
  duplicates_hidden: number
}

export interface FaceGroupResult {
  groups: string[][]
  /** Ids no longer held server-side (too old, or already enrolled). */
  expired: string[]
  /** Who each held face would be recognized as against the people enrolled
   *  now — a scan's own `match` is only true of the moment it ran. */
  matches: Record<string, FaceMatch | null>
}

export interface FaceEnrollSuccess {
  name: string
  enrolled: number
  expired: number
  approved: boolean
  /** True when the photos were added to someone already enrolled. */
  existing: boolean
}

export interface FaceEnrollFailure {
  error: string
  enrolled: 0
  expired: number
}

// Every picked face having expired is a 200 with this shape, not a
// rejection, so callers must check for `error`.
export type FaceEnrollResult = FaceEnrollSuccess | FaceEnrollFailure

export interface FaceBypassEvent {
  clip_id: string
  camera: string
  face_bypass_names: string
  analyzed_at: string
}

export interface FaceBypassStats {
  total_bypassed: number
  by_name: { name: string; count: number }[]
  recent: FaceBypassEvent[]
}

/**
 * Why a clip with faces in it did not count as recognized. Mirrors
 * face_outcomes.py's HELD_BACK_OUTCOMES, which are stored with each analysis.
 */
export type FaceHeldBackReason =
  'unfamiliar' | 'too_small' | 'unclear_ignorable' | 'unclear' | 'not_approved' | 'extra_people' | 'unexamined'

/**
 * What face recognition made of the last `days` days of analyzed clips (the
 * Recognition results panel). Counts only, never who. Faces are counted once
 * per sampled frame they appear in, so they are detections, not people.
 */
export interface FaceRecognitionStats {
  days: number
  recognition_enabled: boolean
  /** Whether `ai_face_recognition_ignore_unclear_faces` is on right now. */
  ignore_unclear_faces: boolean
  clips_checked: number
  clips_with_faces: number
  clips_recognized: number
  /** Of the recognized clips, those that only counted because unclear faces were set aside. */
  clips_set_aside: number
  faces_seen: number
  faces_matched: number
  /** Of the faces that matched nobody, those too blurred, cut off, small or turned away to judge. */
  faces_unclear: number
  held_back: Record<FaceHeldBackReason, number>
}

export type FaceFeedbackReportType = 'false_positive' | 'false_negative'

export interface FaceRecognitionFeedback {
  clip_id: string
  camera: string
  report_type: FaceFeedbackReportType
  note: string
  person_name: string
  created_at: string
}

// ---------------------------------------------------------------------
// Vehicle settings (Vehicles tab)
// ---------------------------------------------------------------------

export interface VehicleSettings {
  car_description: string
}

export interface EscalationModelsResponse {
  enabled: boolean
  models: AiModelEntry[]
  error?: string
}

// ---------------------------------------------------------------------
// Moondream Cloud fine-tuning
// ---------------------------------------------------------------------

export interface MoondreamFinetune {
  finetune_id?: string
  id?: string
  name?: string
  [key: string]: unknown
}

export interface FinetuneListResponse {
  enabled: boolean
  finetunes: MoondreamFinetune[]
}

export interface MoondreamCheckpoint {
  step: number
  [key: string]: unknown
}

export interface CheckpointsResponse {
  enabled: boolean
  checkpoints: MoondreamCheckpoint[]
}

// ---------------------------------------------------------------------
// Notifications
// ---------------------------------------------------------------------

export interface TestEmailResult {
  success: boolean
  message: string
}

// ---------------------------------------------------------------------
// Storage tab: Google Drive backup
// ---------------------------------------------------------------------

export type GDriveBackupPolicy = 'archived_only' | 'all_clips'

export interface GDriveSettings {
  client_id: string
  has_client_secret: boolean
  backup_policy: GDriveBackupPolicy
}

export interface GDriveStatus {
  configured: boolean
  connected: boolean
  /** Google stopped accepting the saved sign-in. The account and backup
   *  folder are kept, the add-on retries quietly, and connecting again
   *  fixes it for good. */
  needs_reauthorization: boolean
  account_email: string
  folder_id: string
  folder_name: string
  /** Uploads held independently of the connection — pausing used to mean
   *  disconnecting, which throws away the OAuth tokens and the chosen
   *  folder to achieve it. */
  uploads_paused: boolean
  /** Why, when the queue paused *itself* (a full Drive). Empty for a pause
   *  the user chose, which needs no explaining back to them. */
  pause_reason: string
}

export type GDriveConnectPhase = 'idle' | 'pending' | 'connected' | 'expired' | 'error'

export interface GDriveConnectState {
  phase: GDriveConnectPhase
  user_code?: string
  verification_url?: string
  expires_in?: number
  account_email?: string
  message?: string
}

export interface GDriveQuota {
  available: boolean
  limit?: number | null
  usage?: number
  usage_in_drive?: number
}

export interface GDriveQueueStatus {
  connected: boolean
  uploads_paused: boolean
  pause_reason: string
  /** Why the queue has stopped trying by itself (a full Drive, a rate
   *  limit), empty when nothing is holding it back. */
  hold_off_reason: string
  hold_off_seconds: number
  /** The backups' size limit is holding new uploads back. */
  limit_reached?: boolean
  pending: number
  processing: number
  completed: number
  failed: number
}

export type GDriveLimitAction = 'stop' | 'delete_oldest'

/** Zero means no limit. */
export interface GDriveCleanupRules {
  retention_days: number
  max_size_gb: number
  limit_action: GDriveLimitAction
}

export interface GDriveRetention extends GDriveCleanupRules {
  /** Null when the backup folder could not be read, which is not "empty". */
  usage: { files: number; bytes: number; protected_files: number; protected_bytes: number } | null
  last_cleanup: { at: string; files: number; bytes: number } | null
}

export interface GDriveCleanupPreview {
  available: boolean
  delete_files?: number
  delete_bytes?: number
}

export interface GDriveFailedUpload {
  clip_id: string
  camera: string
  clip_path: string
  error_message: string
  completed_at: string
}

/** One page of failed uploads plus how many there are in all — a spell of
 *  Drive being unreachable can fail every clip in the library, so the page
 *  on screen is not the size of the problem. */
export interface GDriveFailedUploadsPage {
  items: GDriveFailedUpload[]
  total: number
}

export interface GDriveFolder {
  id: string
  name: string
  modified_time: string
}

export interface GDriveFoldersResponse {
  folders: GDriveFolder[]
}

// ---------------------------------------------------------------------------
// Live View
// ---------------------------------------------------------------------------

export type LiveViewState = 'starting' | 'live' | 'error'

export interface LiveViewStatus {
  active: boolean
  session_id?: string | null
  camera?: string | null
  state?: LiveViewState | null
  error?: string | null
}

export interface LiveViewCamerasResponse {
  cameras: string[]
}

// ---------------------------------------------------------------------------
// Sync Module — arm/disarm the whole system or an individual camera
// ---------------------------------------------------------------------------

export interface SyncModuleCamera {
  name: string
  /** Blink's id for this camera — unlike the name, it survives a rename, so
   * arming sends it back (null only if Blink has not reported one yet). */
  id: string | null
  /** Per-camera arm state (blinkpy's motion_enabled) — whether this camera
   * records on motion while the system is armed. */
  armed: boolean
  /** null when Blink does not say. */
  online: boolean | null
  /** Normalized lowercase ("ok"/"low"), or null for a wired camera with no
   * battery at all (still shown — it can still be armed/disarmed). */
  battery_state: string | null
  battery_level: number | null
  wifi_strength: number | null
  /** blinkpy's product_type, e.g. "catalina" (Blink Outdoor), "owl" (Mini),
   * "lotus" (newer doorbell) — shown as a small badge, not otherwise used. */
  type: string | null
}

export interface SyncModuleInfo {
  name: string
  network_id: number | string | null
  serial: string | null
  /** Sync module firmware version, e.g. "2.13.30". */
  version: string | null
  status: string
  /** null when Blink does not say (a Mini or doorbell with no Sync Module
   * takes this from the device itself). */
  online: boolean | null
  /** Whole-system arm state for this sync module. */
  armed: boolean | null
  region_id: string | null
  local_storage: boolean
  /** Blink says the module's USB drive is full. */
  local_storage_full?: boolean
  /** The drive is full, or nearly so. */
  local_storage_nearly_full?: boolean
  /** Percent of the USB drive in use; null when the module does not report it. */
  usb_storage_used?: number | null
  cameras: SyncModuleCamera[]
}

/** One scheduled arm or disarm, as the Sync Module tab saves it. */
export interface ArmingSchedule {
  /** Empty for a schedule not saved yet; the server gives it one. */
  id: string
  name: string
  enabled: boolean
  action: 'arm' | 'disarm'
  /** 24-hour "HH:MM" on the add-on's own clock. */
  time: string
  /** Weekdays it runs on, 0 = Monday to 6 = Sunday. */
  days: number[]
  scope: 'system' | 'sync_module'
  /** The sync module's name when *scope* is "sync_module", else "". */
  sync_module: string
  network_id: string
}

/** What a schedule last did: "done", "failed" or "missed", and why. */
export interface ArmingScheduleOutcome {
  /** "YYYY-MM-DD" of the day it was for. */
  date: string
  /** "YYYY-MM-DDTHH:MM:SS" when it was settled. */
  at: string
  outcome: 'done' | 'failed' | 'missed'
  detail: string
}

export interface ArmingSchedulesResponse {
  schedules: ArmingSchedule[]
  outcomes: Record<string, ArmingScheduleOutcome>
  /** The add-on's own clock, which the schedule times are read on. */
  clock: { now: string; timezone: string }
}

// ---------------------------------------------------------------------------
// Security Feed — grid of near-live camera snapshot tiles
// ---------------------------------------------------------------------------

export interface SecurityFeedCamerasResponse {
  cameras: string[]
}

export interface SecurityFeedSettings {
  /** Which cameras to show as tiles. Empty means "show every camera" —
   * same convention as ai_car_cameras (see config.py). */
  cameras: string[]
  /** Tiles per row (1-3 — past 3, a tile shrinks too small to make out
   * what a snapshot actually shows). */
  columns: number
  /** How often the frontend re-fetches each tile's snapshot, in seconds
   * (5-300). This does not trigger a new Blink snapshot — it just re-reads
   * whatever the add-on's own poll cycle already cached; see
   * BlinkDownloader.get_camera_snapshot(). */
  refresh_seconds: number
}

// ---------------------------------------------------------------------------
// Storage — archived clip ZIP groups
// ---------------------------------------------------------------------------

export interface ArchiveGroup {
  archive_path: string
  clip_count: number
  total_size: number
  latest_timestamp: string
}

/** What the archive age limit deletes at the next check for new clips. */
export interface ArchiveExpiry {
  archives: number
  clips: number
  bytes: number
  /** Months past the limit that stay, because one of their clips must. */
  kept_archives: number
}

export type ArchiveAgeLimit =
  { available: false } | { available: true; retention_days: number; keep_suspicious: boolean; due: ArchiveExpiry }

export interface ArchiveClipsResponse {
  items: ClipListItem[]
  total: number
}

// ---------------------------------------------------------------------------
// Battery — per-camera state + history (Status tab)
// ---------------------------------------------------------------------------

/** battery_state is "ok"/"low" (Blink's own, reliable classification) or
 * possibly another raw value Blink reports — treat anything other than
 * "low" as normal rather than allow-listing just "ok". battery_level is a
 * coarse, non-percentage signal (not a true 0-100% charge) and
 * battery_voltage is hundredths of a volt (e.g. 165 = 1.65V) — both are
 * nullable since not every camera model reports them, and null is a real
 * "not reported" value, never coerced to 0. */
export interface BatteryHistoryEntry {
  camera: string
  battery_state: string
  battery_level: number | null
  battery_voltage: number | null
  recorded_at: string
}

/** The latest battery reading plus the camera's temperature *right now*.
 * Temperature is never stored (the history only gets a row when the battery
 * state changes), so it is the live figure from the last refresh: `null`
 * for a camera without the sensor and before the add-on has connected to
 * Blink. Celsius and Fahrenheit are both sent so the page does no
 * converting of its own. */
export interface BatteryStatus extends BatteryHistoryEntry {
  temperature_c: number | null
  temperature_f: number | null
}

// ---------------------------------------------------------------------------
// Camera health (camera_health.py)
// ---------------------------------------------------------------------------

export type CameraHealthStatus = 'healthy' | 'offline' | 'weak_wifi' | 'module_offline' | 'unknown'

export interface CameraHealthDevice {
  kind: 'camera' | 'sync_module'
  name: string
  status: CameraHealthStatus
  /** When a problem was first seen (ISO time), or null. */
  since: string | null
  /** The signal as Blink reported it, such as "-61 dBm", or null. */
  wifi: string | null
}

export interface CameraHealth {
  alerts_enabled: boolean
  wait_minutes: number
  devices: CameraHealthDevice[]
}

// ---------------------------------------------------------------------------
// Direct-port access (media_server/access.py)
// ---------------------------------------------------------------------------

/** How this page reached the add-on: "open" when Direct Access Sign-In is
 * off, "ingress" from the Home Assistant sidebar, "session" when signed in
 * on the direct port. `access_token` is what Home Assistant's own calls to
 * the direct port carry — empty while sign-in is off, since nothing then
 * needs one. */
export interface AccessStatus {
  login_enabled: boolean
  via: 'open' | 'ingress' | 'session'
  user: string | null
  access_token: string
}

// ---------------------------------------------------------------------------
// Backup & Restore (media_server/backup.py)
// ---------------------------------------------------------------------------

export interface BackupTablePreview {
  name: string
  label: string
  rows: number
  /** Holds face data, which a backup can be made without. */
  biometric: boolean
}

/** `items` is 1 or 0 for a file, and the number of pictures for a folder. */
export interface BackupFilePreview {
  label: string
  items: number
}

/** Whether a backup can go to Google Drive right now. */
export type BackupDriveState = 'unavailable' | 'not_connected' | 'no_folder' | 'ready'

export interface BackupPreview {
  tables: BackupTablePreview[]
  files: BackupFilePreview[]
  /** Where the clip videos live, which a backup does not carry. */
  clip_folder: string
  gdrive: { state: BackupDriveState; folder: string }
}

export interface BackupDriveResult {
  name: string
  size_bytes: number
  folder: string
  file_id: string
}

export interface BackupUpload {
  upload_id: string
  chunk_bytes: number
}

/** What the merge did with one table: `added` is what was (or, in the
 * summary, would be) written, `skipped` what was already here and is left alone,
 * `updated` what was already here with less learned history than the backup's and
 * is replaced by it. */
export interface RestoreTableRow {
  name: string
  label: string
  rows: number
  added: number
  skipped: number
  updated: number
}

export interface RestoreClipBreakdown {
  already_here: number
  /** Skipped because a record already holds the same video file. */
  same_file: number
  /** Stand-ins made by the library scan that the real record replaces. */
  standins_replaced: number
  with_video: number
  without_video: number
}

/** `new`/`exists`/`merge` before a restore; the rest after it. */
export type RestoreFileStatus =
  'new' | 'exists' | 'merge' | 'restored' | 'replaced' | 'kept' | 'merged' | 'skipped' | 'failed'

export interface RestoreFileRow {
  label: string
  status: RestoreFileStatus
  detail: string
}

export interface RestoreSummary {
  upload_id: string
  created_at: string
  addon_version: string
  clip_folder: string
  /** How many parts of the backup were checked against their checksums. */
  verified_parts: number
  tables: RestoreTableRow[]
  clips: RestoreClipBreakdown
  files: RestoreFileRow[]
}

export interface RestoreCheck {
  label: string
  ok: boolean
  detail: string
}

export interface RestoreReport {
  tables: RestoreTableRow[]
  clips: RestoreClipBreakdown
  files: RestoreFileRow[]
  checks: RestoreCheck[]
  verified: boolean
  restart_needed: boolean
}

// ---------------------------------------------------------------------
// Security Assistant
// ---------------------------------------------------------------------

export interface AssistantSettings {
  /** Empty means "use the provider's configured model". */
  model: string
  /** How many days of clips the assistant reads. */
  days: number
}

export interface AssistantStatus {
  enabled: boolean
  settings: AssistantSettings
  days_choices: number[]
  chat_limit: number
  message_limit: number
  provider?: AiProvider
  default_model?: string
  /** Whether the configured provider can answer questions at all. */
  supported?: boolean
  /** Whether what the assistant reads is sent to a service rather than kept on this network. */
  sends_off_device?: boolean
}

export interface AssistantModelsResponse {
  enabled: boolean
  models: string[]
  default: string
  provider?: AiProvider
}

export interface AssistantClipRef {
  ref: string
  id: string
  camera: string
  timestamp: string
  is_suspicious: boolean
}

export interface AssistantMessage {
  role: 'user' | 'assistant'
  content: string
  at: string
  clips?: AssistantClipRef[]
  model?: string
  days?: number
  prompt_tokens?: number
  completion_tokens?: number
}

export interface AssistantChatSummary {
  id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

export interface AssistantChat extends AssistantChatSummary {
  messages: AssistantMessage[]
}

export interface AssistantAnswer {
  title: string
  messages: AssistantMessage[]
}

export type NotificationChannel = 'email' | 'discord' | 'mobile' | 'ha'

// How real suspicious-activity alerts have fared on one channel.
export interface ChannelDelivery {
  pending: number
  last_delivered_at: string
  last_error: string
  last_error_at: string
}

// Alert rules (media_server/alert_rules.py)
export type AlertSeverity = '' | 'noteworthy' | 'suspicious' | 'critical'

export interface AlertRule {
  quiet_enabled: boolean
  quiet_start: string
  quiet_end: string
  away_only: boolean
  min_severity: AlertSeverity
  critical_always: boolean
}

export interface AlertRuleSet {
  /** The rule for every camera without one of its own. */
  default: AlertRule
  cameras: Record<string, AlertRule>
  /** `person` entities that count as home; empty means all of them. */
  people: string[]
}

export interface AlertPerson {
  entity_id: string
  name: string
  state: string
}

export interface AlertMute {
  /** Empty means every camera. */
  camera: string
  until: string
}

export interface HeldAlert {
  at: string
  camera: string
  clip_id: string
  reason: 'muted' | 'quiet_hours' | 'severity' | 'someone_home'
  severity: string
}

export interface AlertRulesView {
  available: boolean
  rules: AlertRuleSet
  /** A saved file could not be read, so nothing is being held back. */
  load_failed: boolean
  cameras: string[]
  /** null when Home Assistant's people could not be read. */
  people: AlertPerson[] | null
  mutes: AlertMute[]
  held: HeldAlert[]
  /** Whether clips are given a severity at all. */
  severity_available: boolean
  /** The add-on's local clock, which quiet hours are read on. */
  clock: { now: string; timezone: string }
  /** Whether any alert channel is turned on. */
  alerts_configured: boolean
  /** Whether phone alerts carry the mute button. */
  mute_button: boolean
}

/** One suspicious clip of an incident. */
export interface IncidentClip {
  clip_id: string
  camera: string
  timestamp: string
  duration: number
  summary: string | null
  severity: string
  risk_score: number
}

/** Suspicious clips recorded close together, oldest first. */
export interface Incident {
  id: string
  started_at: string
  ended_at: string
  cameras: string[]
  /** The most severe clip's, or '' when no clip was assessed. */
  severity: string
  risk_score: number
  clips: IncidentClip[]
}

export interface IncidentsResponse {
  incidents: Incident[]
  total: number
  /** Only the newest clips were grouped. */
  truncated: boolean
}

export interface IncidentSettings {
  /** One alert per incident; off keeps one alert per clip. */
  enabled: boolean
  gap_minutes: number
  max_minutes: number
}

export interface IncidentSettingsView {
  settings: IncidentSettings
  /** A saved file could not be read, so the defaults are in use. */
  load_failed: boolean
  /** Whether any alert channel is turned on. */
  alerts_configured: boolean
}

// ---------------------------------------------------------------------------
// Dashboard (database/dashboard.py)
// ---------------------------------------------------------------------------

/** One local day, oldest first. */
export interface DashboardDay {
  /** `YYYY-MM-DD` */
  date: string
  clips: number
  /** Clips that need a look. */
  attention: number
  /** Clips with a person in them. */
  people: number
  /** Clips where an approved household member was recognized. */
  household: number
}

/** One of the past 24 hours; each clip is counted in one column only. */
export interface DashboardHour {
  /** Local hour of the day, 0-23. */
  hour: number
  person: number
  vehicle: number
  animal: number
  other: number
}

export interface DashboardClip {
  clip_id: string
  camera: string
  timestamp: string
  summary: string
}

export interface DashboardData {
  days: DashboardDay[]
  today: { attention: number; noted: number; clear: number; unchecked: number }
  hours: DashboardHour[]
  /** The newest clips from today and yesterday that need a look. */
  attention: DashboardClip[]
  /** Whether object detection has said what was in any of these clips. */
  detection: boolean
}
