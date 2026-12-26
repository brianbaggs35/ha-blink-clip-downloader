import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import StateSwitch from './StateSwitch.vue'

const mountSwitch = (props: { checked: boolean; busy?: boolean }) => mount(StateSwitch, { props })
const input = (wrapper: ReturnType<typeof mountSwitch>) => wrapper.get('input')
const isOn = (wrapper: ReturnType<typeof mountSwitch>) => (input(wrapper).element as HTMLInputElement).checked

describe('StateSwitch', () => {
  it('goes back to what is true when nothing is sent for a click', async () => {
    const wrapper = mountSwitch({ checked: true })
    await input(wrapper).trigger('change')
    expect(wrapper.emitted('change')).toEqual([[false]])
    expect(isOn(wrapper)).toBe(true)
  })

  it('shows what was asked for while the request is on its way, then what came of it', async () => {
    const wrapper: ReturnType<typeof mountSwitch> = mount(StateSwitch, {
      props: { checked: false, busy: false, onChange: () => void wrapper.setProps({ busy: true }) },
    })
    await input(wrapper).trigger('change')
    expect(isOn(wrapper)).toBe(true)
    expect(input(wrapper).attributes('disabled')).toBeDefined()

    // Refused: the add-on's state is what it was.
    await wrapper.setProps({ busy: false })
    expect(isOn(wrapper)).toBe(false)

    await input(wrapper).trigger('change')
    await wrapper.setProps({ checked: true })
    await wrapper.setProps({ busy: false })
    expect(isOn(wrapper)).toBe(true)
  })

  it('follows a change made elsewhere', async () => {
    const wrapper = mountSwitch({ checked: false })
    await wrapper.setProps({ checked: true })
    expect(isOn(wrapper)).toBe(true)
  })
})
