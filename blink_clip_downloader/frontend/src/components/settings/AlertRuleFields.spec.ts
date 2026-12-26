import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import InputText from 'primevue/inputtext'
import Select from 'primevue/select'
import ToggleSwitch from 'primevue/toggleswitch'
import AlertRuleFields from './AlertRuleFields.vue'
import type { AlertRule } from '../../api/types'
import { rule } from './testing'

function mountFields(start: AlertRule, severityAvailable = true) {
  const wrapper = mount(AlertRuleFields, {
    props: {
      name: 'Porch',
      severityAvailable,
      modelValue: start,
      'onUpdate:modelValue': (value: AlertRule) => wrapper.setProps({ modelValue: value }),
    },
  })
  return wrapper
}

describe('AlertRuleFields', () => {
  it('shows the times only while quiet hours are on, and keeps every edit', async () => {
    const wrapper = mountFields(rule())
    expect(wrapper.find('input[type="time"]').exists()).toBe(false)
    const [quiet, away, critical] = wrapper.findAllComponents(ToggleSwitch)

    await quiet.vm.$emit('update:modelValue', true)
    const [start, end] = wrapper.findAllComponents(InputText)
    await start.vm.$emit('update:modelValue', '23:15')
    await end.vm.$emit('update:modelValue', '06:30')
    await away.vm.$emit('update:modelValue', true)
    await critical.vm.$emit('update:modelValue', false)

    expect(wrapper.props('modelValue')).toEqual(
      rule({
        quiet_enabled: true,
        quiet_start: '23:15',
        quiet_end: '06:30',
        away_only: true,
        critical_always: false,
      }),
    )
  })

  it('stores "any alert" as no minimum severity', async () => {
    const wrapper = mountFields(rule())
    const select = wrapper.findComponent(Select)
    expect(select.props('modelValue')).toBe('any')

    await select.vm.$emit('update:modelValue', 'suspicious')
    expect(wrapper.props('modelValue').min_severity).toBe('suspicious')

    await select.vm.$emit('update:modelValue', 'any')
    expect(wrapper.props('modelValue').min_severity).toBe('')
  })

  it('names its group and says when severity has no effect', () => {
    const wrapper = mountFields(rule(), false)

    expect(wrapper.get('[role="group"]').attributes('aria-label')).toBe('Rule for Porch')
    expect(wrapper.text()).toContain('Has no effect until Enhanced Detection')
  })
})
