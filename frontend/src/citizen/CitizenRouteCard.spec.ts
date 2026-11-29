import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CitizenRouteCard from './CitizenRouteCard.vue'
import type { TravelOption } from './travelOptions'

const car: TravelOption = { mode: 'driving', name: 'Car', available: true, distance: '3.9 km', duration: '11 min 29 s', level: 'safe', label: 'Safe', reason: '' }
const walk: TravelOption = { mode: 'walking', name: 'Walk', available: true, distance: '3.6 km', duration: '50 min', level: 'caution', label: 'Caution', reason: 'Fire exposure at the destination is unknown.' }
const base = { title: 'Route to Prypiat', distance: '3.9 km', duration: '11 min 29 s', confirming: false, riskLevel: 'safe' as const, riskReason: '' }

describe('citizen route card', () => {
  it('shows both travel options, the selected mode, arrival and an attached start', async () => {
    const wrapper = mount(CitizenRouteCard, { props: { ...base, mode: 'driving', options: [car, walk],
      arrival: 'Arrive 19:11 UTC', attachment: 'Starts at the nearest road, 31 m away' } })
    expect(wrapper.text()).toContain('By car · 3.9 km · 11 min 29 s · Arrive 19:11 UTC')
    expect(wrapper.text()).toContain('Starts at the nearest road, 31 m away')
    const [carButton, walkButton] = wrapper.findAll('.route-mode')
    expect(carButton!.text()).toBe('Car · 3.9 km · 11 min 29 sSafe')
    expect(carButton!.attributes('aria-pressed')).toBe('true')
    expect(walkButton!.text()).toContain('Walk · 3.6 km · 50 min')
    expect(walkButton!.text()).toContain('Fire exposure at the destination is unknown.')
    await walkButton!.trigger('click')
    expect(wrapper.emitted('mode')).toEqual([['walking']])
  })

  it('names the walking mode and disables an unavailable option', () => {
    const unavailable: TravelOption = { mode: 'walking', name: 'Walk', available: false, label: 'Not available for this area', reason: '' }
    const wrapper = mount(CitizenRouteCard, { props: { ...base, mode: 'driving', options: [car, unavailable] } })
    const walkButton = wrapper.findAll('.route-mode')[1]!
    expect(walkButton.attributes('disabled')).toBeDefined()
    expect(walkButton.text()).toBe('WalkNot available for this area')
    const onFoot = mount(CitizenRouteCard, { props: { ...base, distance: '3.6 km', duration: '50 min', mode: 'walking', options: [car, walk] } })
    expect(onFoot.text()).toContain('On foot · 3.6 km · 50 min')
  })

  it('keeps the chosen mode while an evacuation is under way', () => {
    const wrapper = mount(CitizenRouteCard, { props: { ...base, confirming: true, mode: 'driving', options: [car, walk] } })
    expect(wrapper.findAll('.route-mode')[1]!.attributes('disabled')).toBeDefined()
  })
})
