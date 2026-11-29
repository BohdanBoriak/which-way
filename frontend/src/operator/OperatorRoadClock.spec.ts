import { mount } from '@vue/test-utils'
import { expect, it } from 'vitest'
import type { ForecastData, RoadProperties } from '../map/artifacts'
import OperatorRoadClock from './OperatorRoadClock.vue'

const road = (edge_id: string, availability_status: RoadProperties['availability_status'], seconds: number | null) => ({
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: [[30, 51], [30.01, 51.01]] },
  properties: {
    edge_id, forecast_id: 'forecast_1', availability_status, seconds_to_hazard: seconds,
    hazard_arrival_time: seconds === null ? null : new Date(Date.UTC(2020, 3, 23, 19) + seconds * 1000).toISOString(),
    provenance: 'modeled',
  },
})

it('lists modeled impacts first, then unknown roads, and shows more than two rows per page', () => {
  const features = [
    ...Array.from({ length: 12 }, (_, index) => road(`clear_${index}`, 'not_affected_within_horizon', null)),
    road('unknown_1', 'unknown', null),
    road('late', 'predicted_affected', 3600),
    road('early', 'predicted_affected', 1800),
  ]
  const forecast = {
    manifest: { forecast_id: 'forecast_1', forecast_reference_time: '2020-04-23T19:00:00Z', forecast_horizon_s: 7200, forecast_step_s: 1800 },
    layers: [{ role: 'road_clock', features }],
  } as unknown as ForecastData
  const wrapper = mount(OperatorRoadClock, { props: { forecast, offset: 0 } })
  const ids = wrapper.findAll('.road-row').map((item) => item.attributes('title'))
  expect(ids.slice(0, 4)).toEqual(['early', 'late', 'unknown_1', 'clear_0'])
  expect(ids).toHaveLength(10)
  // Readable labels instead of raw edge ids; the id stays in the tooltip.
  const names = wrapper.findAll('.road-name strong').map((item) => item.text())
  expect(names.slice(0, 2)).toEqual(['Road segment 1', 'Road segment 2'])
  expect(wrapper.text()).not.toContain('clear_0')
  wrapper.unmount()
})
