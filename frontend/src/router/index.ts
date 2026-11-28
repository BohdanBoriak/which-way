import { createRouter, createWebHistory, type RouterHistory } from 'vue-router'

const citizenEntry = () => import('../citizen/CitizenEntry.vue')

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  return createRouter({
    history,
    routes: [
      {
        path: '/operator',
        name: 'operator',
        component: () => import('../operator/OperatorView.vue'),
        meta: { title: 'Operator Dashboard' },
      },
      {
        path: '/citizen',
        alias: '/',
        name: 'citizen',
        component: citizenEntry,
        meta: { title: 'Citizen' },
      },
      { path: '/demo', name: 'demo', component: citizenEntry, props: { demonstration: true }, meta: { title: 'Demonstration' } },
      ...(import.meta.env.MODE === 'mock' ? [{
        path: '/demo/alert',
        name: 'demo-alert',
        component: () => import('../citizen/AlertSimulation.vue'),
        meta: { title: 'Simulated emergency alert' },
      }] : []),
      { path: '/:pathMatch(.*)*', redirect: { path: '/', query: {}, hash: '' } },
    ],
  })
}
