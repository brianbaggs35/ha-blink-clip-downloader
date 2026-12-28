import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SettingsPage from './SettingsPage.vue'
import AlertRulesSection from './AlertRulesSection.vue'
import IncidentSettingsSection from './IncidentSettingsSection.vue'

describe('SettingsPage', () => {
  it('introduces the tab and shows its sections', () => {
    const wrapper = mount(SettingsPage, {
      global: { stubs: { AlertRulesSection: true, IncidentSettingsSection: true } },
    })

    expect(wrapper.get('h2').text()).toBe('Settings')
    expect(wrapper.get('.page-intro').text()).toContain('without a restart')
    expect(wrapper.findComponent(AlertRulesSection).exists()).toBe(true)
    expect(wrapper.findComponent(IncidentSettingsSection).exists()).toBe(true)
  })
})
