import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import BulkBar from './BulkBar.vue'

describe('BulkBar', () => {
  it('shows the selected count', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 3, total: 3, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    expect(wrapper.text()).toContain('3 selected')
  })

  it('emits evidence, and offers it only with something selected', async () => {
    const props = { total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false }
    const wrapper = mount(BulkBar, { props: { ...props, count: 1 } })
    const button = () => wrapper.findAll('button').find((b) => b.text().includes('Export evidence'))!
    await button().trigger('click')
    expect(wrapper.emitted('evidence')).toHaveLength(1)
    await wrapper.setProps({ count: 0 })
    expect(button().attributes('disabled')).toBeDefined()
  })

  it('emits star/unstar/tag/delete/zip/cancel', async () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    const press = (label: string) =>
      wrapper
        .findAll('button')
        .find((b) => b.text().includes(label))!
        .trigger('click')
    const buttons = {
      star: '★ Star selected',
      unstar: 'Unstar selected',
      tag: 'Tag selected',
      delete: 'Delete selected',
      zip: 'ZIP',
      cancel: 'Cancel',
    }
    for (const [event, label] of Object.entries(buttons)) {
      await press(label)
      expect(wrapper.emitted(event)).toHaveLength(1)
    }
  })

  it('offers tagging only with something selected', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 0, total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    const tag = wrapper.findAll('button').find((b) => b.text().includes('Tag selected'))!
    expect(tag.attributes('disabled')).toBeDefined()
  })

  it('disables the ZIP button and shows progress text while zipping', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 2, total: 2, zipping: true, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    const zipBtn = wrapper.findAll('button').find((b) => b.text().includes('Zipping'))!
    expect(zipBtn.attributes('disabled')).toBeDefined()
    expect(zipBtn.text()).toContain('Zipping')
  })

  it('hides the Analyze button when AI is not enabled', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    expect(wrapper.text()).not.toContain('Analyze selected')
  })

  it('shows the Analyze button when AI is enabled, and emits analyze', async () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: false, aiEnabled: true, gdriveEnabled: false },
    })
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyze selected'))
    expect(analyzeBtn).toBeTruthy()
    await analyzeBtn!.trigger('click')
    expect(wrapper.emitted('analyze')).toHaveLength(1)
  })

  it('disables the Analyze button and shows progress text while analyzing', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: true, aiEnabled: true, gdriveEnabled: false },
    })
    const analyzeBtn = wrapper.findAll('button').find((b) => b.text().includes('Analyzing'))
    expect(analyzeBtn).toBeTruthy()
    expect(analyzeBtn!.attributes('disabled')).toBeDefined()
  })

  it('hides the Upload to Drive button when Drive is not connected', () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    expect(wrapper.text()).not.toContain('Upload to Drive')
  })

  it('shows the Upload to Drive button when connected, and emits upload', async () => {
    const wrapper = mount(BulkBar, {
      props: { count: 1, total: 1, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: true },
    })
    const uploadBtn = wrapper.findAll('button').find((b) => b.text().includes('Upload to Drive'))
    expect(uploadBtn).toBeTruthy()
    await uploadBtn!.trigger('click')
    expect(wrapper.emitted('upload')).toHaveLength(1)
  })

  it('shows a "Select all" button only when some visible clips are unselected, and it emits selectAll', async () => {
    const partial = mount(BulkBar, {
      props: { count: 2, total: 5, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    const selectAllBtn = partial.findAll('button').find((b) => b.text().includes('Select all'))
    expect(selectAllBtn).toBeTruthy()
    expect(selectAllBtn!.text()).toContain('Select all 5')
    await selectAllBtn!.trigger('click')
    expect(partial.emitted('selectAll')).toHaveLength(1)

    const complete = mount(BulkBar, {
      props: { count: 5, total: 5, zipping: false, analyzing: false, aiEnabled: false, gdriveEnabled: false },
    })
    expect(complete.findAll('button').some((b) => b.text().includes('Select all'))).toBe(false)
  })

  it('disables the delete button and shows progress text while deleting', () => {
    const wrapper = mount(BulkBar, {
      props: {
        count: 2,
        total: 2,
        zipping: false,
        deleting: true,
        analyzing: false,
        aiEnabled: false,
        gdriveEnabled: false,
      },
    })
    const button = wrapper.findAll('button').find((b) => b.text().includes('Deleting'))!
    expect(button.attributes('disabled')).toBeDefined()
  })
})
