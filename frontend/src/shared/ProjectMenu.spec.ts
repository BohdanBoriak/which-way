import { mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { expect, it } from 'vitest'
import ProjectMenu from './ProjectMenu.vue'

it('opens the disclosure and restores focus on Escape and an outside click', async () => {
  const wrapper = mount(ProjectMenu, { attachTo: document.body, props: { satelliteStatus: 'Satellite data is out of date' } })
  try {
    const trigger = wrapper.get('button')
    const panel = wrapper.get('nav')
    expect(trigger.attributes('aria-controls')).toBe(panel.attributes('id'))
    expect(trigger.attributes('aria-expanded')).toBe('false')
    await trigger.trigger('click')
    expect(trigger.attributes('aria-expanded')).toBe('true')
    expect(panel.isVisible()).toBe(true)
    expect(panel.findAll('summary').map((section) => section.text())).toEqual(['How to use', 'Data sources', 'Limits', 'Emergency'])
    expect(panel.text()).toContain('Satellite data is out of date')
    expect(panel.get('a[href="tel:112"]').text()).toBe('Call 112 in Ukraine')
    await panel.get('summary').trigger('keydown', { key: 'Escape' })
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(document.activeElement).toBe(trigger.element)

    await trigger.trigger('click')
    document.body.click()
    await nextTick()
    expect(panel.isVisible()).toBe(false)
    expect(document.activeElement).toBe(trigger.element)
  } finally {
    wrapper.unmount()
  }
})

it('shows an exit in the operator workspace', () => {
  const operator = mount(ProjectMenu, { props: { operator: true } })
  expect(operator.get('a[href="/"]').text()).toBe('Exit operator workspace')
  expect(operator.find('a[href="/operator"]').exists()).toBe(false)
  operator.unmount()
})
