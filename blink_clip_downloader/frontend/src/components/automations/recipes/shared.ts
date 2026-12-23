/** Building blocks shared by more than one recipe.
 *
 * These render *fragments* — a condition, one action — rather than whole
 * documents, so a recipe stays a readable list of the pieces it wants. Every
 * one returns '' when the option it renders is switched off, which is how
 * joinLines() drops it without leaving a gap in the YAML.
 */

import { type RecipeValues, duration, jinjaList, stringValue, trimChar, yamlString, yamlTemplate } from './types'

/** The add-on's own entities, in one place — these strings are a contract
 * with ha_entities.py, not free text (see that module's docstring). */
export const STATUS_SENSOR = 'sensor.blink_downloader_status'
export const LOCAL_STORAGE_SENSOR = 'sensor.blink_local_storage'
export const CLOUD_STORAGE_SENSOR = 'sensor.blink_cloud_storage'
export const CLIP_DOWNLOADED_EVENT = 'blink_clip_downloaded'
export const CLIP_ANALYZED_EVENT = 'blink_clip_analyzed'
export const BATTERY_LOW_EVENT = 'blink_camera_battery_low'

/** The add-on's own sensors from camera_entities.py, part of the same
 * contract. The per-camera ids are built by the functions below. */
export const CONNECTED_SENSOR = 'binary_sensor.blink_downloader_connected'
export const PENDING_ANALYSES_SENSOR = 'sensor.blink_downloader_pending_analyses'
export const FAILED_ANALYSES_SENSOR = 'sensor.blink_downloader_failed_analyses'

/** FNV-1a, the same short hash camera_entities.py uses. */
function fnv1a(text: string): string {
  let value = 0x811c9dc5
  for (const byte of new TextEncoder().encode(text)) value = Math.imul(value ^ byte, 0x01000193) >>> 0
  return value.toString(16).padStart(8, '0')
}

/** The part of an entity id that stands for a camera — camera_slug() in
 * camera_entities.py, which names the entities these recipes point at. */
export function cameraSlug(camera: string): string {
  const plain = camera.normalize('NFKD').replaceAll(/\p{M}/gu, '').toLowerCase()
  const slug = trimChar(plain.replaceAll(/[^a-z0-9]+/g, '_'), '_')
  return slug || `camera_${fnv1a(camera.toLowerCase())}`
}

export function suspiciousSensor(camera: string): string {
  return `binary_sensor.blink_${cameraSlug(camera)}_suspicious`
}

export function lastVerdictSensor(camera: string): string {
  return `sensor.blink_${cameraSlug(camera)}_last_verdict`
}

export function lastFrameImage(camera: string): string {
  return `image.blink_${cameraSlug(camera)}_last_frame`
}

/** The value key RecipeBuilder adds every known camera under, for a recipe
 * that has to name each entity even when no camera is picked. */
export const ALL_CAMERAS_VALUE = 'all_cameras'

/** Where the add-on answers on the LAN, as a starting point for the fields
 * that ask for it.
 *
 * Plain HTTP on purpose: the direct-access port serves HTTP, and Home
 * Assistant calls it server-side — the same situation as notifier.py's
 * Supervisor API URL, which carries this same marker.
 */
export const ADDON_URL_DEFAULT = 'http://homeassistant.local:8099' // NOSONAR

/** The value key RecipeBuilder adds the add-on's access token under — not a
 * form field, so no recipe lists it, but every recipe whose YAML has Home
 * Assistant call the direct port reads it. Empty while Direct Access
 * Sign-In is off (see media_server/access.py). */
export const ACCESS_TOKEN_VALUE = 'access_token'

/** The `headers:` block a rest_command needs to reach the direct port while
 * Direct Access Sign-In is on, or '' when it is off and none is needed. */
export function restCommandAuth(v: RecipeValues): string {
  const token = stringValue(v, ACCESS_TOKEN_VALUE)
  if (!token) return ''
  const authorization = yamlString(`Bearer ${token}`)
  return ['    headers:', `      Authorization: ${authorization}`].join('\n')
}

interface NotifyOptions {
  /** Break through silent mode on the Companion app. */
  critical?: boolean
  /** Attach the camera's own snapshot, via the Generic Camera entities the
   * Dashboards tab sets up. */
  snapshot?: boolean
  /** Where tapping the notification goes. */
  clickPath?: string
}

/** A `notify.*` action, with the Companion app's extras where they earn
 * their place.
 *
 * Every optional block deliberately carries both platforms' keys at once —
 * iOS reads `push.sound.critical` and `url`, Android reads
 * `ttl`/`priority`/`channel` and `clickAction`, and each ignores the
 * other's — so one generated snippet works on whichever phone reads it.
 * They all live under the *inner* `data:`, which is the part the Companion
 * app integration interprets rather than the notify service itself.
 */
export function notifyAction(
  service: string,
  title: string,
  messageTemplate: string,
  options: NotifyOptions = {},
): string {
  const lines = [
    `  - action: ${yamlString(service)}`,
    '    data:',
    `      title: ${yamlString(title)}`,
    `      message: ${yamlTemplate(messageTemplate, 6)}`,
  ]
  const extras: string[] = []
  if (options.critical) {
    extras.push(
      '        push:',
      '          sound:',
      '            name: default',
      '            critical: 1',
      '            volume: 1.0',
      '        ttl: 0',
      '        priority: high',
      '        channel: alarm',
    )
  }
  if (options.snapshot) {
    // Home Assistant's own camera proxy, not the add-on's port: the phone
    // is usually not on the same network, and the proxy URL works wherever
    // the Companion app already reaches Home Assistant.
    extras.push(
      `        image: ${yamlTemplate('/api/camera_proxy/camera.blink_{{ trigger.event.data.camera | slugify }}', 8)}`,
    )
  }
  if (options.clickPath) {
    extras.push(
      `        url: ${yamlString(options.clickPath)}`,
      `        clickAction: ${yamlString(options.clickPath)}`,
    )
  }
  if (extras.length) lines.push('      data:', ...extras)
  return lines.join('\n')
}

interface CastOptions {
  /** The Chromecast-based display to throw the view at. */
  player: string
  /** The dashboard's own URL segment, and the view's within it — both from
   * the Dashboards tab, which generates the view these point at. */
  dashboardPath: string
  viewPath: string
  /** Minutes to leave it up before turning the display off. 0 leaves it. */
  stopAfter: number
  /** Column the list items start at: 2 inside an automation's `actions:`,
   * 4 inside a script's `sequence:`. */
  indent?: number
}

/** Cast a Lovelace view to a display, and optionally put the display back
 * to sleep afterwards.
 *
 * The same four lines plus the same timed teardown are wanted by an
 * automation, by a script, and by every new recipe that shows the cameras
 * on a screen — the only thing that differs between them is how far the
 * block is indented.
 */
export function castViewActions(options: CastOptions): string {
  const pad = ' '.repeat(options.indent ?? 2)
  const player = yamlString(options.player)
  const lines = [
    `${pad}- action: cast.show_lovelace_view`,
    `${pad}  data:`,
    `${pad}    entity_id: ${player}`,
    `${pad}    dashboard_path: ${yamlString(options.dashboardPath)}`,
    `${pad}    view_path: ${yamlString(options.viewPath)}`,
  ]
  if (options.stopAfter > 0) {
    lines.push(
      `${pad}- delay: ${yamlString(duration(options.stopAfter))}`,
      `${pad}- action: media_player.turn_off`,
      `${pad}  target:`,
      `${pad}    entity_id: ${player}`,
    )
  }
  return lines.join('\n')
}

/** Restrict an event-triggered automation to specific cameras. Empty means
 * every camera — the same "empty is all" convention the add-on's own camera
 * options use. */
export function cameraCondition(cameras: string[]): string {
  if (!cameras.length) return ''
  const template = `{{ trigger.event.data.camera in ${jinjaList(cameras)} }}`
  return ['  - condition: template', `    value_template: ${yamlTemplate(template, 4)}`].join('\n')
}

/** Restrict to clips that came from a given source (motion, live view, the
 * Sync Module's USB drive). */
export function sourceCondition(sources: string[]): string {
  if (!sources.length) return ''
  const template = `{{ trigger.event.data.source in ${jinjaList(sources)} }}`
  return ['  - condition: template', `    value_template: ${yamlTemplate(template, 4)}`].join('\n')
}

/** A numeric floor on one of the event payload's numbers. */
export function eventNumberCondition(field: string, minimum: number): string {
  if (!minimum) return ''
  const template = `{{ (trigger.event.data.${field} | float(0)) >= ${minimum} }}`
  return ['  - condition: template', `    value_template: ${yamlTemplate(template, 4)}`].join('\n')
}

/** Only act between two times of day. */
export function timeWindowCondition(after: string, before: string): string {
  if (!after && !before) return ''
  return [
    '  - condition: time',
    after && `    after: ${yamlString(after)}`,
    before && `    before: ${yamlString(before)}`,
  ]
    .filter(Boolean)
    .join('\n')
}

/** Skip everything while a "pause Blink alerts" helper is on (see the
 * Scripts & Helpers tab, which generates the input_boolean itself). */
export function pauseSwitchCondition(entity: string): string {
  if (!entity) return ''
  return ['  - condition: state', `    entity_id: ${yamlString(entity)}`, '    state: "off"'].join('\n')
}

/** `conditions:` with its entries, or the empty list when nothing applies —
 * HA accepts a missing `conditions:` key too, but an explicit empty list
 * makes the generated YAML paste cleanly into the UI editor. */
export function conditionsBlock(parts: string[]): string {
  const used = parts.filter(Boolean)
  if (!used.length) return 'conditions: []'
  return ['conditions:', ...used].join('\n')
}

/** `for: "HH:MM:SS"` under a trigger, or nothing when it is zero. */
export function forDuration(minutes: number, indent = 4): string {
  if (minutes <= 0) return ''
  return `${' '.repeat(indent)}for: ${yamlString(duration(minutes))}`
}
