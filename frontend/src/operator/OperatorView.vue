<script setup lang="ts">
import ForecastMap from '../map/ForecastMap.vue'
import ForecastDetails from '../map/ForecastDetails.vue'
import ModeStatus from '../shared/ModeStatus.vue'
import PrototypeNotice from '../shared/PrototypeNotice.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import AlertForm from './AlertForm.vue'
import ForecastForm from './ForecastForm.vue'
import { useOperator } from './useOperator'

const {
  scenarios, scenarioId, scenario, incident, forecast, offset, jobId, jobStatus, loadingScenarios,
  loadingScenario, busy, polling, listError, scenarioError, actionError, fetchScenarios, selectScenario,
  createIncident, startForecast, retryPolling, refresh, stopPolling,
} = useOperator()
</script>

<template>
  <header class="app-header">
    <h1>WHICH WAY · Operator Dashboard</h1>
    <ModeStatus />
  </header>
  <PrototypeNotice />
  <main class="workbench operator-workbench">
    <div class="workbench-controls">
      <section class="panel">
        <h2>Incident</h2>
        <StatusMessage :loading="loadingScenarios || loadingScenario" :error="listError || scenarioError"
          :empty="!scenarios.length ? 'No scenarios available.' : ''" />
        <button v-if="listError" type="button" @click="fetchScenarios">Retry scenarios</button>
        <button v-if="scenarioError" type="button" @click="selectScenario">Retry scenario</button>
        <label v-if="scenarios.length" class="field">Scenario
          <select v-model="scenarioId" :disabled="busy">
            <option v-for="item in scenarios" :key="item.scenario_id" :value="item.scenario_id">
              {{ item.name }} · {{ item.scenario_type }}
            </option>
          </select>
        </label>
        <template v-if="scenario">
          <p>{{ scenario.description }}</p>
          <details>
            <summary>Configured sources and destinations</summary>
            <ul v-if="scenario.data_sources.length" class="compact-list">
              <li v-for="source in scenario.data_sources" :key="source.source_id">
                {{ source.name }} · {{ source.provenance }} · {{ source.dataset_reference }}
              </li>
            </ul>
            <p v-else>No configured sources.</p>
            <ul v-if="scenario.evacuation_points.length" class="compact-list">
              <li v-for="point in scenario.evacuation_points" :key="point.destination_id">
                {{ point.name }} · {{ point.verification_status.replaceAll('_', ' ') }}
              </li>
            </ul>
          </details>
          <button v-if="!incident" type="button" :disabled="busy" @click="createIncident">Create incident</button>
        </template>
        <template v-if="incident">
          <p><code>{{ incident.incident_id }}</code> · {{ incident.status }}</p>
          <nav class="actions" aria-label="Incident actions">
            <RouterLink :to="{ name: 'citizen', query: { incident_id: incident.incident_id } }" target="_blank" rel="noopener">Open Citizen Interface</RouterLink>
            <button type="button" class="secondary" :disabled="busy" @click="refresh">Refresh incident</button>
          </nav>
        </template>
        <StatusMessage v-if="!incident" :loading="busy" :error="actionError" />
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
      <ForecastDetails v-if="forecast" v-model="offset" :data="forecast" />
      <AlertForm v-if="scenario" :key="forecast?.manifest.forecast_id ?? scenario.scenario_id"
        :bounds="forecast?.manifest.bounds ?? scenario.bounds"
        :reference-time="forecast?.manifest.forecast_reference_time ?? scenario.reference_time" />
    </div>
    <ForecastMap class="workbench-map" label="Operator map" :bounds="scenario?.bounds" :data="forecast" :offset="offset" />
  </main>
</template>
