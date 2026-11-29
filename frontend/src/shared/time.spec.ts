import { expect, it } from 'vitest'
import { formatUtcShort } from './time'

it('shows replay times with their date and an explicit UTC label', () => {
  expect(formatUtcShort('2020-04-23T19:16:00Z')).toBe('23 Apr 2020, 19:16 UTC')
  expect(formatUtcShort('2020-04-23T23:59:59Z', 'uk-UA')).toMatch(/^23 квіт\.? 2020.*23:59 UTC$/)
})
