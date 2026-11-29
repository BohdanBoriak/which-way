import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import LiveGuidanceAction from './LiveGuidanceAction.vue'
import { takePendingStart } from './queryStart'

const push = vi.hoisted(() => vi.fn())
vi.mock('vue-router', () => ({ useRouter: () => ({ push }) }))
afterEach(() => {
  push.mockReset()
  sessionStorage.clear()
})

it('checks a route from the chosen point without putting coordinates in the URL', async () => {
  const wrapper = mount(LiveGuidanceAction, { props: { position: [30.512345, 50.454321], incidentId: 'incident_live_1' } })
  expect(wrapper.get('button').text()).toBe('Check a route from here')
  await wrapper.get('button').trigger('click')
  expect(push).toHaveBeenCalledExactlyOnceWith({ name: 'citizen', query: { incident_id: 'incident_live_1' } })
  expect(JSON.stringify(push.mock.calls)).not.toMatch(/30\.51|50\.45|lon|lat/)
  expect(takePendingStart('incident_live_1')).toEqual([30.512345, 50.454321])
  expect(takePendingStart('incident_live_1')).toBeUndefined()
  wrapper.unmount()
})

it('shows the live forecast assumptions', () => {
  const wrapper = mount(LiveGuidanceAction, { props: { position: [30.5, 50.4] } })
  const items = wrapper.findAll('details li').map((item) => item.text())
  expect(items).toHaveLength(4)
  expect(items.join(' ')).toContain('Experimental decision-support prototype')
  expect(items.join(' ')).toContain('heat signal')
  wrapper.unmount()
})
