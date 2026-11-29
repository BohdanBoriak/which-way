import { language } from '../shared/locale'

const copy = {
  en: {
    action: 'Get a route away from this fire',
    label: 'Current event · live satellite data, experimental forecast',
    building: 'Building a forecast from the satellite detection… ~20–40 s',
    waiting: 'The forecast is still running. Checking again…',
    opening: 'Forecast ready. Opening the route view…',
    noHotspot: 'No recent nominal or high confidence satellite detection is close enough to build a forecast.',
    noThreat: 'The nearest satellite detection is {distance} km away, beyond {radius} km. An evacuation route is not needed now. Follow official information.',
    tooFar: 'This point is too far from the detection for one forecast area. Choose a point closer to the fire.',
    busy: 'Another forecast is being prepared. Try again in a minute.',
    limit: 'The hourly limit for new live forecasts is reached. Try again later.',
    unavailable: 'A live forecast could not be prepared right now. Follow official instructions.',
    failed: 'The forecast could not be completed for this detection.',
    detection: 'Detection {distance} km away · {time}',
    assumptions: 'Assumptions and limits',
  },
  uk: {
    action: 'Побудувати маршрут від вогню',
    label: 'Поточна подія · актуальні супутникові дані, експериментальний прогноз',
    building: 'Будуємо прогноз за супутниковим виявленням… ~20–40 с',
    waiting: 'Прогноз ще розраховується. Перевіряємо ще раз…',
    opening: 'Прогноз готовий. Відкриваємо маршрут…',
    noHotspot: 'Поблизу немає свіжого виявлення з нормальною чи високою достовірністю, щоб побудувати прогноз.',
    noThreat: 'Найближче супутникове виявлення за {distance} км, далі ніж {radius} км. Маршрут евакуації зараз не потрібен. Стежте за офіційною інформацією.',
    tooFar: 'Точка надто далеко від виявлення для однієї зони прогнозу. Виберіть точку ближче до вогню.',
    busy: 'Зараз готується інший прогноз. Спробуйте за хвилину.',
    limit: 'Досягнуто погодинного ліміту нових прогнозів. Спробуйте пізніше.',
    unavailable: 'Зараз не вдалося підготувати прогноз. Дотримуйтеся офіційних інструкцій.',
    failed: 'Не вдалося завершити прогноз для цього виявлення.',
    detection: 'Виявлення за {distance} км · {time}',
    assumptions: 'Припущення та обмеження',
  },
} as const

export type LiveGuidanceMessage = keyof typeof copy.en

export function guidanceText(key: LiveGuidanceMessage, values?: Record<string, string | number>) {
  const text: string = copy[language.value][key]
  return values ? text.replace(/\{(\w+)\}/g, (token, name: string) => String(values[name] ?? token)) : text
}
