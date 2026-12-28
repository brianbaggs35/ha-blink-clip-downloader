import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import EntityReferenceCard from './EntityReferenceCard.vue'

describe('EntityReferenceCard', () => {
  it('documents every sensor and event the add-on publishes', () => {
    const text = mount(EntityReferenceCard).text()
    for (const entity of [
      'sensor.blink_downloader_status',
      'sensor.blink_local_storage',
      'sensor.blink_cloud_storage',
      'sensor.blink_usb_storage',
      'binary_sensor.blink_downloader_connected',
      'sensor.blink_downloader_pending_analyses',
      'sensor.blink_downloader_failed_analyses',
      'binary_sensor.blink_<camera>_suspicious',
      'sensor.blink_<camera>_last_verdict',
      'image.blink_<camera>_last_frame',
      'sensor.blink_camera_health',
      'blink_clip_downloaded',
      'blink_clip_analyzed',
      'blink_camera_battery_low',
    ]) {
      expect(text).toContain(entity)
    }
  })

  it('says how often the storage sensors are written', () => {
    expect(mount(EntityReferenceCard).text()).toContain('once per poll cycle')
  })

  it('lists the assets of an analyzed clip and says only automatic analyses fire the event', () => {
    const row = mount(EntityReferenceCard)
      .findAll('tr')
      .find((tr) => tr.text().startsWith('blink_clip_analyzed'))!

    expect(row.text()).toContain('face_recognized, assets, model, path')
    expect(row.text()).toContain('automatic AI analysis')
    expect(row.text()).toContain('not Analyze now or Test Analysis')
  })
})
