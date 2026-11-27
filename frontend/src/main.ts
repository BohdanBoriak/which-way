import { createApp } from 'vue'
import App from './App.vue'
import './assets/main.css'
import { createAppRouter } from './router'

const router = createAppRouter()

router.afterEach((to) => {
  const title = typeof to.meta.title === 'string' ? to.meta.title : null
  document.title = title ? `${title} · WHICH WAY` : 'WHICH WAY'
})

createApp(App).use(router).mount('#app')
