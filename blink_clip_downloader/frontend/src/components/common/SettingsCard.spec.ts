import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SettingsCard from './SettingsCard.vue'

describe('SettingsCard', () => {
  it('is a section named by its heading', () => {
    const wrapper = mount(SettingsCard, { props: { title: 'Mute alerts' }, slots: { default: '<p>body</p>' } })

    const heading = wrapper.get('h3')
    expect(heading.text()).toBe('Mute alerts')
    expect(wrapper.get('section').attributes('aria-labelledby')).toBe(heading.attributes('id'))
    expect(wrapper.text()).toContain('body')
    expect(wrapper.find('.settings-card-subtitle').exists()).toBe(false)
    expect(wrapper.find('.settings-card-actions').exists()).toBe(false)
  })

  it('shows a subtitle and actions when given', () => {
    const wrapper = mount(SettingsCard, {
      props: { title: 'Mute alerts', subtitle: 'For a while' },
      slots: { actions: '<button>Save</button>' },
    })

    expect(wrapper.get('.settings-card-subtitle').text()).toBe('For a while')
    expect(wrapper.get('.settings-card-actions button').text()).toBe('Save')
  })
})
