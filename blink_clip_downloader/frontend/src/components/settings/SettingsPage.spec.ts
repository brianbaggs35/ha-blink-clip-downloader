import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SettingsPage from './SettingsPage.vue'
import AlertRulesSection from './AlertRulesSection.vue'

describe('SettingsPage', () => {
  it('introduces the tab and shows the alert rules', () => {
    const wrapper = mount(SettingsPage, { global: { stubs: { AlertRulesSection: true } } })

    expect(wrapper.get('h2').text()).toBe('Settings')
    expect(wrapper.get('.page-intro').text()).toContain('without a restart')
    expect(wrapper.findComponent(AlertRulesSection).exists()).toBe(true)
  })
})
