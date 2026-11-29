import { mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import { setLanguage } from '../shared/locale'
import LiveGuidanceAction from './LiveGuidanceAction.vue'

vi.mock('vue-router', () => ({ useRouter: () => ({ push: vi.fn() }) }))

afterEach(() => setLanguage('en'))

it('shows the live forecast assumptions in Ukrainian', () => {
  setLanguage('uk')
  const wrapper = mount(LiveGuidanceAction, { props: { position: [30.5, 50.4] } })
  const items = wrapper.findAll('details li').map((item) => item.text())
  expect(items).toHaveLength(4)
  for (const item of items) expect(item).toMatch(/[А-Яа-яІіЇїЄєҐґ]{4,}/u)
  expect(items.join(' ')).toContain('Експериментальний прототип')
  expect(items.join(' ')).toContain('тепловий сигнал')
  wrapper.unmount()
})
