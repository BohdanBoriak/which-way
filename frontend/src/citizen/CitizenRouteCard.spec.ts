import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import CitizenRouteCard from './CitizenRouteCard.vue'
import type { TravelOption } from './travelOptions'

const car: TravelOption = { mode: 'driving', name: 'Car', available: true, distance: '3.9 km', duration: '11 min 29 s', level: 'safe', label: 'No modeled fire', reason: '' }
const walk: TravelOption = { mode: 'walking', name: 'Walk', available: true, distance: '3.6 km', duration: '50 min', level: 'caution', label: 'Caution', reason: 'Fire exposure at the destination is unknown.' }
const base = { title: 'Route to Prypiat', distance: '3.9 km', duration: '11 min 29 s', confirming: false, riskLevel: 'safe' as const, riskReason: '' }

describe('citizen route card', () => {
  it('shows both travel options, the selected mode, arrival and an attached start', async () => {
    const wrapper = mount(CitizenRouteCard, { props: { ...base, mode: 'driving', options: [car, walk],
      arrival: 'Estimated arrival 19:11 UTC', attachment: 'Starts at the nearest road, 31 m away' } })
    expect(wrapper.text()).toContain('By car · 3.9 km · 11 min 29 s · Estimated arrival 19:11 UTC')
    expect(wrapper.text()).toContain('Starts at the nearest road, 31 m away')
    const [carButton, walkButton] = wrapper.findAll('.route-mode')
    expect(carButton!.text()).toBe('Car · 3.9 km · 11 min 29 sNo modeled fire')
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

describe('citizen route card · walking contract v0.5', () => {
  it('shows one compact road-type line and a walk that is too far while the car stays selectable', async () => {
    const tooFar: TravelOption = { mode: 'walking', name: 'Walk', available: true, level: 'unsafe', note: 'too far (over 5 km)',
      label: 'No route', reason: 'Driving may be needed.' }
    const wrapper = mount(CitizenRouteCard, { props: { ...base, mode: 'driving', options: [car, tooFar],
      roads: '2.3 km road · 0.8 km track · 0.5 km path' } })
    expect(wrapper.get('.route-roads').text()).toBe('2.3 km road · 0.8 km track · 0.5 km path')
    const [carButton, walkButton] = wrapper.findAll('.route-mode')
    expect(walkButton!.get('strong').text()).toBe('Walk · too far (over 5 km)')
    expect(walkButton!.text()).toContain('Driving may be needed.')
    expect(walkButton!.attributes('disabled')).toBeUndefined()
    expect(carButton!.attributes('disabled')).toBeUndefined()
    expect(mount(CitizenRouteCard, { props: base }).find('.route-roads').exists()).toBe(false)
  })
})

describe('citizen route card · risk in guidance', () => {
  const steps = ['Start at A.', 'Follow the highlighted driving route on the map.', 'Confirm arrival at B.']

  it('keeps the risk level and reason visible in the steps view and starts a caution route', async () => {
    const wrapper = mount(CitizenRouteCard, { props: { ...base, riskLevel: 'caution', riskReason: 'Fire exposure at the destination is unknown.', guidance: steps } })
    const risk = wrapper.get('.route-risk')
    expect(risk.attributes('data-risk')).toBe('caution')
    expect(risk.text()).toContain('Caution')
    expect(risk.text()).toContain('Fire exposure at the destination is unknown.')
    const start = wrapper.get('button.route-cta')
    expect(start.attributes('disabled')).toBeUndefined()
    await start.trigger('click')
    expect(wrapper.emitted('begin')).toHaveLength(1)
  })

  it('shows an unsafe route for review but never lets it be started', async () => {
    const reason = 'The destination may be reached by the modeled fire.'
    const wrapper = mount(CitizenRouteCard, { props: { ...base, riskLevel: 'unsafe', riskReason: reason, guidance: steps } })
    expect(wrapper.get('.route-risk').text()).toContain('Unsafe')
    expect(wrapper.get('.route-risk').text()).toContain(reason)
    expect(wrapper.findAll('li')).toHaveLength(3)
    const start = wrapper.get('button.route-cta')
    expect(start.text()).toBe('Start route')
    expect(start.attributes('disabled')).toBeDefined()
    expect(wrapper.get('#route-blocked').text())
      .toBe('Not recommended: the destination may be reached by the modeled fire. Follow official instructions.')
    await start.trigger('click')
    expect(wrapper.emitted('begin')).toBeUndefined()
  })

  it('names an unverified destination next to its title', () => {
    const wrapper = mount(CitizenRouteCard, { props: { ...base, verification: 'Unverified destination' } })
    expect(wrapper.get('.route-verification').text()).toBe('Unverified destination')
    expect(mount(CitizenRouteCard, { props: base }).find('.route-verification').exists()).toBe(false)
  })
})
