<script setup lang="ts">
import { tr } from '../shared/locale'
import { computed, nextTick, ref, shallowRef, useTemplateRef, watch } from 'vue'
import type { ComparedRoutes } from '../api/types'
import { destinationAtRisk, routeRisk } from '../api/routeRisk'
import { frameForDeparture } from '../map/forecastFrame'
import ForecastMap from '../map/ForecastMap.vue'
import ForecastDetails from '../map/ForecastDetails.vue'
import ModeStatus from '../shared/ModeStatus.vue'
import ProjectMenu from '../shared/ProjectMenu.vue'
import ScenarioNotice from '../shared/ScenarioNotice.vue'
import ScenarioProvenance from '../shared/ScenarioProvenance.vue'
import StatusMessage from '../shared/StatusMessage.vue'
import { mockMode } from '../shared/mode'
import { atOffset, formatUtc, fromUtcInput } from '../shared/time'
import AlertForm from './AlertForm.vue'
import DeadlinePanel from './DeadlinePanel.vue'
import ForecastForm from './ForecastForm.vue'
import LiveFireStart from './LiveFireStart.vue'
import OpenIncidentForm from './OpenIncidentForm.vue'
import OperatorRoadClock from './OperatorRoadClock.vue'
import RouteComparison from './RouteComparison.vue'
import type { TravelMode } from './routeMode'
import ScenarioDetails from './ScenarioDetails.vue'
import { shortScenarioLabel } from './scenarioLabel'
import { useOperator } from './useOperator'

const {
  scenarios, scenarioId, scenario, incident, forecast, offset, jobId, jobStatus, loadingScenarios,
  loadingScenario, busy, polling, listError, scenarioError, actionError, fetchScenarios, selectScenario,
  createIncident, openIncidentById, startForecast, retryPolling, refresh, stopPolling,
} = useOperator()
const incidentHeading = useTemplateRef('incident-heading')
type Workspace = 'map' | 'roads' | 'scenario' | 'incident' | 'forecast' | 'layers' | 'analysis' | 'comparison' | 'alerts'
const workspace = ref<Workspace>('map')
const tools = ['scenario', 'forecast', 'layers', 'analysis', 'comparison', 'alerts'] as const
const selectedTool = computed(() => tools.find((tool) => tool === workspace.value) ?? '')
const mapWorkspace = computed(() => workspace.value === 'map' || workspace.value === 'analysis')
const deadlineNode = ref('')
const deadlineOverride = ref('')
const deadlineError = ref('')
const deadlineTime = computed(() => workspace.value === 'analysis' && forecast.value
  ? deadlineOverride.value || atOffset(forecast.value.manifest.forecast_reference_time, offset.value) : undefined)
const comparison = shallowRef<ComparedRoutes>()
const comparedRoute = computed(() => comparison.value?.route.status === 'route_found' ? comparison.value.route : undefined)
const comparedRisk = computed(() => comparedRoute.value && routeRisk(comparedRoute.value))
const comparisonBlockers = computed(() => comparison.value?.explanation?.comparisons
  .filter(({ strategy }) => strategy !== 'adaptive')
  .flatMap(({ first_blocking_constraint: blocker }) => blocker ? [blocker.edge_id] : []))
const comparedDeparture = ref('')
// Mode chosen in the comparison form (deadline labels follow it) and the mode of the route shown on the map.
const comparisonMode = ref<TravelMode>('driving')
const comparedMode = ref<TravelMode>('driving')
const showComparedRoute = computed(() => workspace.value === 'map' && comparison.value && comparedDeparture.value
  && forecast.value && frameForDeparture(forecast.value.manifest, comparedDeparture.value) === offset.value)
const hasDeadlines = computed(() => forecast.value?.layers.some(({ role }) => role === 'evacuation_deadlines'))
const roadOffset = computed(() => {
  const time = deadlineTime.value ?? (showComparedRoute.value ? comparedDeparture.value : undefined)
  return time && forecast.value
    ? (Date.parse(time) - Date.parse(forecast.value.manifest.forecast_reference_time)) / 1000 : undefined
})

watch(() => incident.value?.incident_id, async (id) => {
  if (!id || (mockMode && loadingScenario.value)) return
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
  deadlineNode.value = ''
  deadlineOverride.value = ''
  deadlineError.value = ''
  setComparedRoute(undefined)
  if (data && workspace.value === 'forecast') workspace.value = 'map'
  if (!data && ['comparison', 'layers'].includes(workspace.value)) workspace.value = 'map'
})

async function openIncident() {
  await createIncident()
  if (!incident.value && actionError.value) workspace.value = 'scenario'
}

async function openLiveScenario(created: { scenario_id: string }) {
  await fetchScenarios()
  scenarioId.value = created.scenario_id
}

function selectTool(event: Event) {
  workspace.value = (event.target as HTMLSelectElement).value as Workspace
}

function changeFrame(frame: number) {
  deadlineOverride.value = ''
  deadlineError.value = ''
  offset.value = frame
}

function setDeadlineTime(value: string) {
  const manifest = forecast.value?.manifest
  if (!manifest) return
  if (!value) {
    changeFrame(offset.value)
    return
  }
  try {
    const time = fromUtcInput(value)
    const frame = frameForDeparture(manifest, time)
    if (frame === undefined) throw new RangeError()
    offset.value = frame
    deadlineOverride.value = time
    deadlineError.value = ''
  } catch {
    deadlineError.value = 'Enter a model time within the published forecast window. The map retains the last valid time.'
  }
}

function setComparedRoute(result: ComparedRoutes | undefined, departure = '', mode: TravelMode = 'driving') {
  comparison.value = result
  comparedDeparture.value = result ? departure : ''
  comparedMode.value = mode
}

function openComparedRoute() {
  if (!forecast.value) return
  const frame = frameForDeparture(forecast.value.manifest, comparedDeparture.value)
  if (frame !== undefined) changeFrame(frame)
  workspace.value = 'map'
}
</script>

<template>
  <div class="operator-console">
    <header class="operator-header">
      <button type="button" class="operator-situations" :aria-pressed="workspace === 'scenario'" :title="tr('Situations')" @click="workspace = 'scenario'">
        <span aria-hidden="true">◇</span> <span class="operator-situations-label">{{ tr('Situations') }}</span>
      </button>
      <label v-if="scenarios.length" class="operator-scenario">
        <span class="operator-sr">{{ tr('Scenario') }}</span>
        <select v-model="scenarioId" :disabled="busy" :title="scenario?.name">
          <option v-for="item in scenarios" :key="item.scenario_id" :value="item.scenario_id" :title="item.name">
            {{ item.scenario_type === 'synthetic' && scenarios.length === 1 ? tr('Situation') : shortScenarioLabel(item.name) }}
          </option>
        </select>
      </label>
      <h1>WHICH WAY <span>/ {{ tr('Operator') }}</span></h1>
      <p v-if="scenario" class="operator-mode" :data-scenario-type="scenario.scenario_type">
        {{ tr({ synthetic: 'Training simulation', historical: 'Historical replay · observed data', current: 'Current event · live data' }[scenario.scenario_type]) }}
      </p>
      <nav class="operator-actions" :aria-label="tr('Workspaces')">
        <label class="operator-tool-picker" :class="{ 'operator-tool-picker--active': selectedTool }">
          <span class="operator-sr">{{ tr('Operator tools') }}</span>
          <select :value="selectedTool" @change="selectTool">
            <option value="" disabled>{{ tr('Tools') }}</option>
            <option value="scenario">{{ tr('Scenario') }}</option>
            <option v-if="incident" value="forecast">{{ tr('Forecast') }}</option>
            <option v-if="forecast" value="layers">{{ tr('Layers') }}</option>
            <option v-if="hasDeadlines" value="analysis">{{ tr(comparisonMode === 'walking' ? 'Car deadlines' : 'Deadlines') }}</option>
            <option v-if="forecast && scenario" value="comparison">{{ tr('Compare routes') }}</option>
            <option v-if="scenario" value="alerts" title="Galileo Emergency Warning Satellite Service">{{ tr('Galileo alerts') }}</option>
          </select>
        </label>
        <button type="button" :aria-pressed="workspace === 'map'" @click="workspace = 'map'">{{ tr('Map') }}</button>
        <button type="button" :aria-pressed="workspace === 'roads'" @click="workspace = 'roads'">Road Clock</button>
        <button v-if="incident" type="button" :aria-pressed="workspace === 'incident'" @click="workspace = 'incident'">{{ tr('Incident') }}</button>
      </nav>
      <button v-if="scenario && !incident" type="button" class="operator-primary" :disabled="busy || loadingScenario" @click="openIncident">{{ tr('Create incident') }}</button>
      <ModeStatus v-if="!mockMode" @retry="fetchScenarios" />
      <ProjectMenu operator />
    </header>

    <main class="operator-main" :class="{ 'operator-main--map': mapWorkspace }">
      <div v-show="mapWorkspace" class="operator-overview" :class="{ 'operator-overview--deadlines': workspace === 'analysis' }">
        <aside v-if="workspace === 'analysis'" class="operator-sidebar">
          <DeadlinePanel v-model="deadlineNode"
            :forecast="forecast" :scenario="scenario" :time="deadlineTime" :error="deadlineError" :travel-mode="comparisonMode" @time="setDeadlineTime" />
        </aside>
        <ForecastMap class="operator-map" :label="tr('Operator map')" :bounds="scenario?.bounds" :data="forecast"
          :offset="offset" :road-offset="roadOffset" :active="mapWorkspace" :route="showComparedRoute ? comparedRoute?.geometry : undefined"
          :route-risk="comparedRisk?.level" :travel-mode="showComparedRoute ? comparedMode : undefined" :destination="showComparedRoute ? comparedRoute?.destination : undefined"
          :destination-at-risk="destinationAtRisk(comparedRisk)" :blockers="showComparedRoute ? comparisonBlockers : undefined"
          :deadline-time="deadlineTime" :deadline-node="deadlineNode" :visibility="workspace === 'map'"
          @select-deadline="deadlineNode = $event" @frame="changeFrame" dark />
        <div v-if="scenario" class="operator-map-label">
          {{ scenario.name }}
          <small v-if="showComparedRoute">{{ tr('Adaptive departure') }} · {{ tr(comparedMode === 'walking' ? 'Walk' : 'Car') }} · {{ formatUtc(comparedDeparture) }}</small>
        </div>
        <ScenarioNotice :notice-key="mapWorkspace && scenario && (forecast || scenario.scenario_type === 'synthetic') ? scenario.scenario_id : undefined"
          :message="tr(scenario?.scenario_type === 'synthetic' ? 'Wildfire training scenario' : 'Wildfire forecast')" />
      </div>
      <div v-show="workspace === 'roads'" class="operator-timeline">
        <OperatorRoadClock :forecast="forecast" :offset="offset" @update:offset="changeFrame" />
      </div>

      <div v-show="!mapWorkspace && workspace !== 'roads'" id="operator-tools" class="operator-tools">
        <section v-show="workspace === 'scenario'" class="panel">
          <h2>{{ tr('Wildfire scenario') }}</h2>
          <StatusMessage :loading="loadingScenarios || loadingScenario" :error="listError || scenarioError"
            :empty="!scenarios.length ? 'No scenarios available.' : ''" />
          <button v-if="listError || (!loadingScenarios && !scenarios.length)" type="button" @click="fetchScenarios">
            {{ tr(listError ? 'Retry scenarios' : 'Refresh scenarios') }}
          </button>
          <button v-if="scenarioError" type="button" @click="selectScenario">{{ tr('Retry scenario') }}</button>
          <ScenarioDetails v-if="scenario" :scenario="scenario" :manifest="forecast?.manifest" />
          <OpenIncidentForm :disabled="busy || loadingScenario" @open="openIncidentById" />
          <StatusMessage v-if="!incident || workspace === 'scenario'" :loading="busy" :error="actionError" />
        </section>
        <LiveFireStart v-if="!mockMode" v-show="workspace === 'scenario'" :bounds="scenario?.bounds" :disabled="busy"
          @created="openLiveScenario" />

        <section v-if="incident" v-show="workspace === 'incident'" class="panel" aria-labelledby="incident-heading">
          <h2 id="incident-heading" ref="incident-heading" tabindex="-1">{{ tr('Incident') }} {{ incident.status }}</h2>
          <p><code>{{ incident.incident_id }}</code></p>
          <p v-if="incident.forecast_id === null" role="status">{{ tr('No forecast has been published yet.') }}</p>
          <ScenarioProvenance v-if="forecast" compact :scenario-type="forecast.manifest.scenario_type"
            :sources="forecast.manifest.sources" :limitations="forecast.manifest.limitations" :model="forecast.manifest.model" />
          <nav class="actions" :aria-label="tr('Incident actions')">
            <RouterLink :to="{ name: 'citizen', query: { incident_id: incident.incident_id } }" target="_blank" rel="noopener">{{ tr('Open Citizen Interface') }}</RouterLink>
            <button type="button" class="secondary" :disabled="busy" @click="refresh">{{ tr('Refresh incident') }}</button>
            <button type="button" @click="workspace = 'forecast'">{{ tr(forecast ? 'Configure forecast' : 'Prepare forecast') }}</button>
          </nav>
          <StatusMessage v-if="workspace === 'incident'" :loading="busy && !polling" :error="actionError" />
        </section>

        <section v-if="incident && scenario" v-show="workspace === 'forecast'" class="panel">
          <h2>{{ tr('Forecast') }}</h2>
          <ForecastForm :key="scenario.scenario_id" :scenario="scenario"
            :disabled="busy || jobStatus === 'pending' || jobStatus === 'running'" @start="startForecast" />
          <p v-if="jobId" role="status">
            <code>{{ jobId }}</code> · {{ jobStatus }}<template v-if="polling"> · {{ tr('Checking status…') }}</template>
          </p>
          <div class="actions">
            <button v-if="polling" class="secondary" type="button" @click="stopPolling">{{ tr('Stop checking') }}</button>
            <button v-else-if="jobId && jobStatus !== 'failed' && (actionError || jobStatus !== 'completed')"
              class="secondary" type="button" :disabled="busy" @click="retryPolling">{{ tr('Resume checking') }}</button>
          </div>
          <StatusMessage v-if="workspace === 'forecast'" :loading="busy && !polling" :error="actionError"
            :empty="!forecast ? 'No published forecast is displayed.' : ''" />
        </section>
        <ForecastDetails v-if="forecast" v-show="workspace === 'layers'" v-model="offset" :data="forecast"
          lock-frame operator :frame-label="tr('Selected forecast frame')" />
        <RouteComparison v-if="forecast && scenario" v-show="workspace === 'comparison'" :key="forecast.manifest.forecast_id"
          :forecast="forecast" :scenario="scenario" v-model:travel-mode="comparisonMode" @route="setComparedRoute" @show-map="openComparedRoute" />
        <AlertForm v-if="scenario" v-show="workspace === 'alerts'"
          :key="forecast?.manifest.forecast_id ?? (incident?.incident_id || scenario.scenario_id)"
          :scenario-id="scenario.scenario_id" :incident-id="incident?.incident_id" :forecast="forecast" :offset="offset"
          :bounds="forecast?.manifest.bounds ?? scenario.bounds"
          :reference-time="forecast?.manifest.forecast_reference_time ?? scenario.reference_time" />
      </div>
    </main>
    <footer>{{ tr((mockMode && !scenario) || scenario?.scenario_type === 'synthetic' ? 'Training scenario · Synthetic test data' : 'Experimental decision-support prototype.') }}</footer>
  </div>
</template>

<style scoped src="./operatorConsole.css"></style>
