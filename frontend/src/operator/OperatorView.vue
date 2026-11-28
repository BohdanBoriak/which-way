<script setup lang="ts">
import { useTemplateRef, watch } from 'vue'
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
watch(() => incident.value?.incident_id, (id) => {
  if (id) incidentHeading.value?.focus()
}, { flush: 'post' })
</script>

<template>
  <div class="operator-console">
    <header class="operator-header">
      <h1>WHICH WAY <span>/ ДСНС</span><span class="operator-sr"> · Operator Dashboard</span></h1>
      <label v-if="scenarios.length" class="operator-scenario">
        <span class="operator-sr">Сценарій</span>
        <select v-model="scenarioId" :disabled="busy">
          <option v-for="item in scenarios" :key="item.scenario_id" :value="item.scenario_id">
            {{ item.scenario_type === 'synthetic' ? 'Навчальний сценарій' : item.name }} · {{ item.scenario_id }}
          </option>
        </select>
      </label>
      <nav class="operator-actions" aria-label="Інструменти оператора">
        <a href="#operator-tools">Інструменти</a>
        <a v-if="incident" href="#incident-heading">Дії інциденту</a>
        <button v-if="scenario && !incident" type="button" class="operator-primary" :disabled="busy" @click="createIncident">Створити інцидент</button>
      </nav>
      <ModeStatus @retry="fetchScenarios" />
    </header>

    <main class="operator-main">
      <div class="operator-overview">
        <aside class="operator-sidebar">
          <div v-if="scenario" class="operator-alert">
            <strong>Лісова пожежа</strong>
            <span>{{ scenario.scenario_type === 'synthetic' ? 'Навчальний сценарій · синтетичні дані' : scenario.name }}</span>
          </div>
          <OperatorRoadClock :forecast="forecast" :offset="offset" compact />
        </aside>
        <ForecastMap class="operator-map" label="Operator map" :bounds="scenario?.bounds" :data="forecast" :offset="offset" dark />
      </div>
      <div class="operator-timeline">
        <OperatorRoadClock :forecast="forecast" v-model:offset="offset" />
      </div>

      <div id="operator-tools" class="operator-tools">
      <section class="panel">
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

      <section v-if="incident" class="panel" aria-labelledby="incident-heading">
        <h2 id="incident-heading" ref="incident-heading" tabindex="-1">Incident {{ incident.status }}</h2>
        <p><code>{{ incident.incident_id }}</code></p>
        <p v-if="incident.forecast_id === null" role="status">No forecast has been published yet.</p>
        <nav class="actions" aria-label="Incident actions">
          <RouterLink :to="{ name: 'citizen', query: { incident_id: incident.incident_id } }" target="_blank" rel="noopener">Open Citizen Interface</RouterLink>
          <RouterLink v-if="mockMode" :to="{ name: 'demo-alert', query: { incident_id: incident.incident_id } }">Preview simulated alert</RouterLink>
          <button type="button" class="secondary" :disabled="busy" @click="refresh">Refresh incident</button>
        </nav>
      </section>

      <section v-if="incident && scenario" class="panel">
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
        <StatusMessage :loading="busy && !polling" :error="actionError"
          :empty="!forecast ? 'No published forecast is displayed.' : ''" />
      </section>
      <ForecastDetails v-if="forecast" v-model="offset" :data="forecast" lock-frame frame-label="Вибраний кадр прогнозу" />
      <PlannedAnalysis v-if="incident" />
      <AlertForm v-if="mockMode && scenario" :key="forecast?.manifest.forecast_id ?? scenario.scenario_id"
        :bounds="forecast?.manifest.bounds ?? scenario.bounds"
        :reference-time="forecast?.manifest.forecast_reference_time ?? scenario.reference_time" />
      </div>
      <footer>Експериментальний інструмент підтримки рішень. Дотримуйтеся офіційних вказівок ДСНС.</footer>
    </main>
  </div>
</template>

<style scoped src="./operatorConsole.css"></style>
