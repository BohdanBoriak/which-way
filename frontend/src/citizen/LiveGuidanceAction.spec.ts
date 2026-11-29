import { mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import LiveGuidanceAction from './LiveGuidanceAction.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

it('shows the live forecast assumptions', () => {
  const wrapper = mount(LiveGuidanceAction, { props: { position: [30.5, 50.4] } })
  const items = wrapper.findAll('details li').map((item) => item.text())
  expect(items).toHaveLength(4)
  expect(items.join(' ')).toContain('Experimental decision-support prototype')
  expect(items.join(' ')).toContain('heat signal')
  wrapper.unmount()
})
