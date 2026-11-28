<script setup lang="ts">
import { computed, nextTick, ref, useTemplateRef, watch } from 'vue'
import ForecastMap from '../map/ForecastMap.vue'
import ForecastDetails from '../map/ForecastDetails.vue'
import ModeStatus from '../shared/ModeStatus.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import AlertForm from './AlertForm.vue'
import ForecastForm from './ForecastForm.vue'
import OperatorRoadClock from './OperatorRoadClock.vue'
import PlannedAnalysis from './PlannedAnalysis.vue'
import ScenarioDetails from './ScenarioDetails.vue'
import { useOperator } from './useOperator'

const {
  scenarios, scenarioId, scenario, incident, forecast, offset, jobId, jobStatus, loadingScenarios,
  loadingScenario, busy, polling, listError, scenarioError, actionError, fetchScenarios, selectScenario,
  createIncident, startForecast, retryPolling, refresh, stopPolling,
} = useOperator()
const incidentHeading = useTemplateRef('incident-heading')
type Workspace = 'map' | 'roads' | 'scenario' | 'incident' | 'forecast' | 'layers' | 'analysis' | 'alerts'
const workspace = ref<Workspace>('map')
const tools = ['scenario', 'forecast', 'layers', 'analysis', 'alerts'] as const
const selectedTool = computed(() => tools.find((tool) => tool === workspace.value) ?? '')

watch(() => incident.value?.incident_id, async (id) => {
  if (!id) return
  workspace.value = 'incident'
  await nextTick()
  incidentHeading.value?.focus({ preventScroll: true })
})
watch(scenarioId, () => {
  if (!['map', 'roads', 'scenario'].includes(workspace.value)) workspace.value = 'map'
})
watch([listError, scenarioError], ([list, details]) => {
  if (list || details) workspace.value = 'scenario'
})
watch(forecast, (data) => {
  if (data && workspace.value === 'forecast') workspace.value = 'map'
})

async function openIncident() {
  await createIncident()
  if (!incident.value && actionError.value) workspace.value = 'scenario'
}

function selectTool(event: Event) {
  workspace.value = (event.target as HTMLSelectElement).value as Workspace
}
</script>

<template>
  <div class="operator-console">
    <header class="operator-header">
      <h1>WHICH WAY <span>/ ДСНС</span><span class="operator-sr"> · Operator Dashboard</span></h1>
      <label v-if="scenarios.length" class="operator-scenario">
        <span class="operator-sr">Сценарій</span>
        <select v-model="scenarioId" :disabled="busy">
          <option v-for="item in scenarios" :key="item.scenario_id" :value="item.scenario_id">
            {{ item.scenario_type === 'synthetic' && scenarios.length === 1 ? 'Навчальний сценарій' : item.name }}
          </option>
        </select>
      </label>
      <nav class="operator-actions" aria-label="Робочі вкладки">
        <button type="button" :aria-pressed="workspace === 'map'" @click="workspace = 'map'">Карта</button>
        <button type="button" :aria-pressed="workspace === 'roads'" @click="workspace = 'roads'">Road Clock</button>
        <label class="operator-tool-picker" :class="{ 'operator-tool-picker--active': selectedTool }">
          <span class="operator-sr">Інструменти оператора</span>
          <select :value="selectedTool" @change="selectTool">
            <option value="" disabled>Інструменти</option>
            <option value="scenario">Сценарій і дані</option>
            <option v-if="incident" value="forecast">Запуск прогнозу</option>
            <option v-if="forecast" value="layers">Шари прогнозу</option>
            <option v-if="incident" value="analysis">Аналіз евакуації</option>
            <option v-if="mockMode && scenario" value="alerts">Galileo EWSS</option>
          </select>
        </label>
        <button v-if="incident" type="button" :aria-pressed="workspace === 'incident'" @click="workspace = 'incident'">Інцидент</button>
      </nav>
      <button v-if="scenario && !incident" type="button" class="operator-primary" :disabled="busy" @click="openIncident">Створити інцидент</button>
      <ModeStatus @retry="fetchScenarios" />
    </header>

    <main class="operator-main" :class="{ 'operator-main--map': workspace === 'map' }">
      <div v-show="workspace === 'map'" class="operator-overview" :class="{ 'operator-overview--forecast': forecast }">
        <aside class="operator-sidebar">
          <div v-if="scenario" class="operator-alert">
            <span class="operator-alert-icon" aria-hidden="true">⚠</span>
            <div>
              <strong>Лісова пожежа</strong>
              <span>{{ scenario.scenario_type === 'synthetic' ? 'Навчальний сценарій' : scenario.name }}</span>
            </div>
          </div>
          <button v-else type="button" class="operator-link" @click="workspace = 'scenario'">Відкрити каталог сценаріїв</button>
          <OperatorRoadClock :forecast="forecast" :offset="offset" compact />
        </aside>
        <ForecastMap class="operator-map" label="Operator map" :bounds="scenario?.bounds" :data="forecast"
          :offset="offset" :active="workspace === 'map'" dark />
        <p v-if="scenario" class="operator-map-label">{{ scenario.name }}</p>
      </div>
      <div v-show="workspace === 'map' || workspace === 'roads'" class="operator-timeline"
        :class="{ 'operator-timeline--overview': workspace === 'map' }">
        <OperatorRoadClock :forecast="forecast" v-model:offset="offset" />
      </div>

      <div v-show="workspace !== 'map' && workspace !== 'roads'" id="operator-tools" class="operator-tools">
        <section v-show="workspace === 'scenario'" class="panel">
          <h2>Wildfire scenario</h2>
          <StatusMessage :loading="loadingScenarios || loadingScenario" :error="listError || scenarioError"
            :empty="!scenarios.length ? 'No scenarios available.' : ''" />
          <button v-if="listError || (!loadingScenarios && !scenarios.length)" type="button" @click="fetchScenarios">
            {{ listError ? 'Retry scenarios' : 'Refresh scenarios' }}
          </button>
          <button v-if="scenarioError" type="button" @click="selectScenario">Retry scenario</button>
          <ScenarioDetails v-if="scenario" :scenario="scenario" />
          <StatusMessage v-if="!incident" :loading="busy" :error="actionError" />
        </section>

        <section v-if="incident" v-show="workspace === 'incident'" class="panel" aria-labelledby="incident-heading">
          <h2 id="incident-heading" ref="incident-heading" tabindex="-1">Incident {{ incident.status }}</h2>
          <p><code>{{ incident.incident_id }}</code></p>
          <p v-if="incident.forecast_id === null" role="status">No forecast has been published yet.</p>
          <nav class="actions" aria-label="Incident actions">
            <RouterLink :to="{ name: 'citizen', query: { incident_id: incident.incident_id } }" target="_blank" rel="noopener">Open Citizen Interface</RouterLink>
            <RouterLink v-if="mockMode" :to="{ name: 'demo-alert', query: { incident_id: incident.incident_id } }">Preview simulated alert</RouterLink>
            <button type="button" class="secondary" :disabled="busy" @click="refresh">Refresh incident</button>
            <button type="button" @click="workspace = 'forecast'">{{ forecast ? 'Налаштувати прогноз' : 'Підготувати прогноз' }}</button>
          </nav>
          <StatusMessage v-if="workspace === 'incident'" :loading="busy && !polling" :error="actionError" />
        </section>

        <section v-if="incident && scenario" v-show="workspace === 'forecast'" class="panel">
          <h2>Forecast</h2>
          <ForecastForm :key="scenario.scenario_id" :scenario="scenario"
            :disabled="busy || jobStatus === 'pending' || jobStatus === 'running'" @start="startForecast" />
          <p v-if="jobId" role="status">
            <code>{{ jobId }}</code> · {{ jobStatus }}<template v-if="polling"> · Checking status…</template>
          </p>
          <div class="actions">
            <button v-if="polling" class="secondary" type="button" @click="stopPolling">Stop checking</button>
            <button v-else-if="jobId && jobStatus !== 'failed' && (actionError || jobStatus !== 'completed')"
              class="secondary" type="button" :disabled="busy" @click="retryPolling">Resume checking</button>
          </div>
          <StatusMessage v-if="workspace === 'forecast'" :loading="busy && !polling" :error="actionError"
            :empty="!forecast ? 'No published forecast is displayed.' : ''" />
        </section>
        <ForecastDetails v-if="forecast" v-show="workspace === 'layers'" v-model="offset" :data="forecast" lock-frame frame-label="Вибраний кадр прогнозу" />
        <PlannedAnalysis v-if="incident" v-show="workspace === 'analysis'" />
        <AlertForm v-if="mockMode && scenario" v-show="workspace === 'alerts'" :key="forecast?.manifest.forecast_id ?? scenario.scenario_id"
          :bounds="forecast?.manifest.bounds ?? scenario.bounds"
          :reference-time="forecast?.manifest.forecast_reference_time ?? scenario.reference_time" />
      </div>
    </main>
    <footer :class="{ 'operator-footer--demo': mockMode }">Експериментальний інструмент. Дотримуйтеся офіційних вказівок ДСНС.</footer>
  </div>
</template>

<style scoped src="./operatorConsole.css"></style>
