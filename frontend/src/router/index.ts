import { createRouter, createWebHistory, type RouterHistory } from 'vue-router'

export function createAppRouter(history: RouterHistory = createWebHistory()) {
  return createRouter({
    history,
    routes: [
      { path: '/', redirect: '/operator' },
      {
        path: '/operator',
        name: 'operator',
        component: () => import('../operator/OperatorView.vue'),
        meta: { title: 'Operator Dashboard' },
      },
      {
        path: '/citizen',
        name: 'citizen',
        component: () => import('../citizen/CitizenView.vue'),
        meta: { title: 'Citizen' },
      },
      ...(import.meta.env.MODE === 'mock' ? [{
        path: '/demo/alert',
        name: 'demo-alert',
        component: () => import('../citizen/AlertSimulation.vue'),
        meta: { title: 'Simulated emergency alert' },
      }] : []),
      { path: '/:pathMatch(.*)*', redirect: '/operator' },
    ],
  })
}
