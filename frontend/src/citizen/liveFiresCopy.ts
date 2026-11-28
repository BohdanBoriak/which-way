import { language } from '../shared/locale'

const copy = {
  en: {
    caption: 'NASA FIRMS VIIRS · last 24 h',
    updated: 'updated {time}',
    stale: 'data is out of date',
    noGuarantee: 'No points does not mean no fire.',
    truncated: 'Showing {shown} of {count}. Zoom in to see all.',
    source: 'Data source',
    low: 'low',
    nominal: 'nominal',
    high: 'high',
    legend: 'Detection confidence',
    unavailable: 'Satellite fire data is unavailable right now.',
    disabled: 'Satellite fire layer is off on this server.',
    loading: 'Loading satellite fire data…',
  },
  uk: {
    caption: 'NASA FIRMS VIIRS · останні 24 год',
    updated: 'оновлено {time}',
    stale: 'дані застарілі',
    noGuarantee: 'Відсутність точок не гарантує безпеки.',
    truncated: 'Показано {shown} з {count}. Наблизьте карту, щоб побачити всі.',
    source: 'Джерело даних',
    low: 'низька',
    nominal: 'середня',
    high: 'висока',
    legend: 'Достовірність виявлення',
    unavailable: 'Супутникові дані про вогонь зараз недоступні.',
    disabled: 'Супутниковий шар вогню вимкнено на цьому сервері.',
    loading: 'Завантаження супутникових даних…',
  },
} as const

export type LiveFiresMessage = keyof typeof copy.en

export function liveFiresText(key: LiveFiresMessage, values?: Record<string, string | number>) {
  const text: string = copy[language.value][key]
  return values ? text.replace(/\{(\w+)\}/g, (token, name: string) => String(values[name] ?? token)) : text
}
