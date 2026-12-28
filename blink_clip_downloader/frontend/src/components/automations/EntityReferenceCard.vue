<script setup lang="ts">
/** What the add-on actually publishes to Home Assistant.
 *
 * Every row here is something ha_entities.py, camera_entities.py or app.py
 * really writes — the
 * builders on the other tabs generate YAML against exactly these names, so
 * this table doubles as the reference for anyone writing their own.
 */
const SENSORS = [
  {
    entity: 'sensor.blink_downloader_status',
    state: 'Clips downloaded, in total',
    attributes: 'session_downloads, used_mb, free_gb, last_download, total_downloaded',
  },
  {
    entity: 'sensor.blink_local_storage',
    state: 'Percent of the clip library quota in use (of the disk, when no quota is set)',
    attributes: 'basis, percent_used, clips_used_gb, clips_used_mb, quota_gb, disk_free_gb, disk_total_gb',
  },
  {
    entity: 'sensor.blink_cloud_storage',
    state: 'Percent of the cloud backup account in use — unknown when it is not connected or is unlimited',
    attributes:
      'provider, configured, connected, unlimited, percent_used, used_gb, drive_files_gb, total_gb, free_gb, pending_uploads, failed_uploads, uploaded_clips, uploads_paused, pause_reason',
  },
  {
    entity: 'sensor.blink_usb_storage',
    state: 'Percent of the Sync Module USB drive in use (only where the Sync Module reports it)',
    attributes: 'percent_used, full, drives',
  },
  {
    entity: 'binary_sensor.blink_downloader_connected',
    state: 'On while the add-on is signed in and Blink answers',
    attributes: '—',
  },
  {
    entity: 'sensor.blink_downloader_pending_analyses',
    state: 'Clips waiting for AI analysis',
    attributes: '—',
  },
  {
    entity: 'sensor.blink_downloader_failed_analyses',
    state: 'Clips whose AI analysis failed',
    attributes: '—',
  },
  {
    entity: 'binary_sensor.blink_<camera>_suspicious',
    state: 'On for a set time after a suspicious clip from that camera',
    attributes: 'camera, until, clip_id, severity, risk_score, confidence, event_type, summary, recorded_at',
  },
  {
    entity: 'sensor.blink_<camera>_last_verdict',
    state: 'When that camera’s latest verdict was reached',
    attributes: 'camera, clip_id, suspicious, severity, risk_score, confidence, event_type, summary, recorded_at',
  },
  {
    entity: 'image.blink_<camera>_last_frame',
    state: 'The key frame of that camera’s latest analyzed clip (only with MQTT set up in Home Assistant)',
    attributes: '—',
  },
  {
    entity: 'sensor.blink_camera_health',
    state: 'Cameras and Sync Modules that are offline or have weak Wi-Fi, once that has lasted',
    attributes: 'offline, weak_wifi, sync_modules_offline',
  },
]

const EVENTS = [
  {
    event: 'blink_clip_downloaded',
    when: 'Each clip, as it lands on disk',
    data: 'clip_id, camera, path, timestamp, size_bytes, duration, source',
  },
  {
    event: 'blink_clip_analyzed',
    when: 'Each finished automatic AI analysis, suspicious or not (not Analyze now or Test Analysis)',
    data: 'clip_id, camera, is_suspicious, confidence, summary, risk_score, severity, event_type, evidence_quality, face_recognized, assets, model, path',
  },
  {
    event: 'blink_camera_battery_low',
    when: 'A camera transitions to low battery — once per transition, not per poll',
    data: 'camera, battery_state, battery_level, battery_voltage',
  },
]
</script>

<template>
  <div class="entity-ref">
    <h4 class="ref-head">Sensors</h4>
    <div class="table-scroll">
      <table class="event-table">
        <thead>
          <tr>
            <th>Entity</th>
            <th>State</th>
            <th>Attributes</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in SENSORS" :key="row.entity">
            <td>
              <code>{{ row.entity }}</code>
            </td>
            <td>{{ row.state }}</td>
            <td class="ref-attrs">{{ row.attributes }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <h4 class="ref-head">Events</h4>
    <div class="table-scroll">
      <table class="event-table">
        <thead>
          <tr>
            <th>Event</th>
            <th>Fired</th>
            <th>Data</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in EVENTS" :key="row.event">
            <td>
              <code>{{ row.event }}</code>
            </td>
            <td>{{ row.when }}</td>
            <td class="ref-attrs">{{ row.data }}</td>
          </tr>
        </tbody>
      </table>
    </div>

    <p class="ref-note">
      The two storage sensors are written once per poll cycle and once at startup, so a threshold automation is current
      within a poll interval of a restart. The AI features are only needed for <code>blink_clip_analyzed</code>, the two
      analysis counts and the sensors of each camera. <code>&lt;camera&gt;</code> is the camera's name in lower case
      with underscores, such as <code>front_door</code>.
    </p>
  </div>
</template>

<style scoped>
.ref-head {
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--text);
  margin: 0.2rem 0 0.4rem;
}
.ref-attrs {
  font-size: 0.74rem;
  color: var(--muted);
}
.ref-note {
  font-size: 0.79rem;
  color: var(--muted);
  line-height: 1.55;
  margin: 0.8rem 0 0;
}
</style>
