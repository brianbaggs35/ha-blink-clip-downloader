import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import SettingRow from './SettingRow.vue'

describe('SettingRow', () => {
  it('labels the control it is given the id of', () => {
    const wrapper = mount(SettingRow, {
      props: { label: 'Quiet hours', description: 'No alerts at night', inputId: 'quiet' },
      slots: { default: '<input id="quiet" />' },
    })

    expect(wrapper.get('label').attributes('for')).toBe('quiet')
    expect(wrapper.get('label').text()).toBe('Quiet hours')
    expect(wrapper.get('.setting-row-description').text()).toBe('No alerts at night')
  })

  it("hands a control without an id the name's id", () => {
    const wrapper = mount(SettingRow, {
      props: { label: 'Days' },
      slots: { default: '<template #default="{ labelId }"><div :aria-labelledby="labelId" /></template>' },
    })

    expect(wrapper.find('label').exists()).toBe(false)
    expect(wrapper.find('.setting-row-description').exists()).toBe(false)
    const name = wrapper.get('.setting-row-label')
    expect(wrapper.get('[aria-labelledby]').attributes('aria-labelledby')).toBe(name.attributes('id'))
  })
})
