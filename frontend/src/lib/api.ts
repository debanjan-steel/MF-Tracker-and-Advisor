import axios from 'axios'
import { useAuthStore } from '../store/authStore'

const BASE = import.meta.env.VITE_API_URL || '/api'

export const api = axios.create({
  baseURL: BASE,
  timeout: 30000,
})

// Helper to reliably retrieve token from localStorage or persisted auth store
export const getAuthToken = (): string | null => {
  let token = localStorage.getItem('access_token')
  if (token && token !== 'undefined' && token !== 'null' && token.trim() !== '') {
    return token.trim()
  }
  try {
    const persisted = localStorage.getItem('mf-auth')
    if (persisted) {
      const parsed = JSON.parse(persisted)
      if (parsed?.state?.token && parsed.state.token !== 'undefined' && parsed.state.token !== 'null') {
        const fallback = String(parsed.state.token).trim()
        localStorage.setItem('access_token', fallback)
        return fallback
      }
    }
  } catch {}
  return null
}

export const getRefreshToken = (): string | null => {
  let token = localStorage.getItem('refresh_token')
  if (token && token !== 'undefined' && token !== 'null' && token.trim() !== '') {
    return token.trim()
  }
  try {
    const persisted = localStorage.getItem('mf-auth')
    if (persisted) {
      const parsed = JSON.parse(persisted)
      if (parsed?.state?.refreshToken && parsed.state.refreshToken !== 'undefined' && parsed.state.refreshToken !== 'null') {
        const fallback = String(parsed.state.refreshToken).trim()
        localStorage.setItem('refresh_token', fallback)
        return fallback
      }
    }
  } catch {}
  return null
}

// Inject auth token on every request safely
api.interceptors.request.use((cfg) => {
  const token = getAuthToken()
  if (token) {
    cfg.headers.Authorization = `Bearer ${token}`
  } else {
    delete cfg.headers.Authorization
  }
  return cfg
})

let isRefreshing = false
let failedQueue: Array<{
  resolve: (token: string) => void
  reject: (err: any) => void
}> = []

const processQueue = (error: any, token: string | null = null) => {
  failedQueue.forEach((prom) => {
    if (error) {
      prom.reject(error)
    } else if (token) {
      prom.resolve(token)
    }
  })
  failedQueue = []
}

// Auto-handle session expiration on 401 with silent auto-refresh
api.interceptors.response.use(
  (res) => res,
  async (err) => {
    const originalRequest = err.config
    if (!originalRequest) {
      return Promise.reject(err)
    }

    const url = String(originalRequest.url || '')

    // 1. NEVER intercept or trigger auto-logout on /auth/ endpoints
    if (
      url.includes('/auth/login') ||
      url.includes('/auth/signup') ||
      url.includes('/auth/check-email') ||
      url.includes('/auth/forgot-password') ||
      url.includes('/auth/refresh')
    ) {
      return Promise.reject(err)
    }

    if (err.response?.status === 401 && !originalRequest._retry) {
      // If the request had NO authorization header, do not treat as session expired
      const authHeader =
        originalRequest.headers?.Authorization ||
        originalRequest.headers?.authorization
      if (!authHeader) {
        return Promise.reject(err)
      }

      const refreshToken = getRefreshToken()

      if (refreshToken) {
        if (isRefreshing) {
          return new Promise<any>((resolve, reject) => {
            failedQueue.push({
              resolve: (newToken: string) => {
                originalRequest.headers.Authorization = `Bearer ${newToken}`
                resolve(api(originalRequest))
              },
              reject: (error: any) => reject(error),
            })
          })
        }

        originalRequest._retry = true
        isRefreshing = true

        try {
          const res = await axios.post(`${BASE}/auth/refresh`, {
            refresh_token: refreshToken,
          })
          const newAccessToken = res.data?.access_token
          const newRefreshToken = res.data?.refresh_token || refreshToken

          if (newAccessToken) {
            localStorage.setItem('access_token', newAccessToken)
            if (newRefreshToken) {
              localStorage.setItem('refresh_token', newRefreshToken)
            }
            try {
              useAuthStore.getState().setToken(newAccessToken, newRefreshToken)
            } catch {}

            processQueue(null, newAccessToken)
            originalRequest.headers.Authorization = `Bearer ${newAccessToken}`
            return api(originalRequest)
          }
        } catch (refreshErr) {
          processQueue(refreshErr, null)
          localStorage.removeItem('access_token')
          localStorage.removeItem('refresh_token')
          if (typeof window !== 'undefined') {
            window.dispatchEvent(new CustomEvent('mf-auth-unauthorized'))
          }
          return Promise.reject(refreshErr)
        } finally {
          isRefreshing = false
        }
      }

      // No refresh token: clear and signal unauthorized
      localStorage.removeItem('access_token')
      localStorage.removeItem('refresh_token')
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('mf-auth-unauthorized'))
      }
    }

    return Promise.reject(err)
  }
)

// ── Auth ────────────────────────────────────────────────────────────
export const authAPI = {
  checkEmail: (email: string) =>
    api.get('/auth/check-email', { params: { email } }),
  signup: (email: string, password: string) =>
    api.post('/auth/signup', { email, password }),
  login: (email: string, password: string) =>
    api.post('/auth/login', { email, password }),
  refreshToken: (refreshToken: string) =>
    axios.post(`${BASE}/auth/refresh`, { refresh_token: refreshToken }),
  logout: () => api.post('/auth/logout'),
  deleteAccount: () => api.delete('/auth/delete-account/confirm', { data: { confirm: true } }),
  forgotPassword: (email: string) =>
    api.post('/auth/forgot-password', { email }),
  changePassword: (oldPassword: string, newPassword: string) =>
    api.post('/auth/change-password', { old_password: oldPassword, new_password: newPassword }),
}

// ── Funds ────────────────────────────────────────────────────────────
export const fundsAPI = {
  search: (q: string) => api.get('/funds/search', { params: { q } }),
  scheme: (code: number) => api.get(`/funds/${code}`),
  navHistory: (code: number, years = 1.0) =>
    api.get(`/funds/${code}/nav`, { params: { years } }),
  latestNav: (code: number) => api.get(`/funds/${code}/latest-nav`),
  navOnDate: (code: number, date: string) =>
    api.get(`/funds/${code}/nav-on-date`, { params: { date } }),
}

// ── Analytics ────────────────────────────────────────────────────────
export const analyticsAPI = {
  timingScore: (code: number) => api.get(`/analytics/timing/${code}`),
  macroDanger: () => api.get('/analytics/macro-danger/live'),
  scorecard: (code: number) => api.get(`/analytics/scorecard/${code}`),
  backtest: (code: number, monthly: number, years: number) =>
    api.get(`/analytics/backtest/${code}`, { params: { monthly_amount: monthly, years } }),
  stressScenarios: () => api.get('/analytics/stress-test/scenarios'),
  stressSyncEvents: () => api.post('/analytics/stress-test/sync-events'),
  stressAddEvent: (data: any) => api.post('/analytics/stress-test/add-event', data),
  stressTest: (scenario: string, portfolioValue = 500000) =>
    api.get(`/analytics/stress-test/${scenario}`, { params: { portfolio_value: portfolioValue } }),
  stressSimulate: (data: {
    portfolio_value: number
    holdings?: any[]
    scenario_key: string
    custom_drawdown_pct?: number
    custom_recovery_months?: number
    custom_macro_inputs?: any
  }) => api.post('/analytics/stress-test/simulate', data),
  monteCarlo: (code: number, days = 30, simulations = 1000) =>
    api.get(`/analytics/monte-carlo/${code}`, { params: { horizon_days: days, simulations } }),
  monteCarloPortfolio: (portfolio_value: number, days = 30, holdings?: any[]) =>
    api.post('/analytics/monte-carlo/portfolio', { portfolio_value, horizon_days: days, holdings }),
  portfolioForecast: (holdings?: any[]) =>
    api.post('/analytics/portfolio-forecast', { holdings }),
  forecastRecalibrate: (holdings?: any[]) =>
    api.post('/analytics/forecast-recalibrate', { holdings }),
  macroAnalogue: () => api.get('/analytics/macro-analogue/current'),
  thermometer: (code = 122640, category = 'Equity') =>
    api.get(`/analytics/thermometer/${code}`, { params: { category } }),
  thermometerBatch: (schemes: { scheme_code: number; scheme_name?: string; category?: string }[]) =>
    api.post('/analytics/thermometer/batch', { schemes }),
  dudScan: (code = 122640) => api.get(`/analytics/dud-scan/${code}`),
}

// ── Planner ──────────────────────────────────────────────────────────
export const plannerAPI = {
  sipDates: () => api.get('/planner/sip-dates'),
  tacticalPlan: (capital: number, monthlyLimit?: number, strategyMode = 'tactical') =>
    api.post('/planner/tactical-plan', { capital, monthly_limit: monthlyLimit, strategy_mode: strategyMode }),
  allocationAdvice: (capital: number, timingScore = 60, dangerScore = 20) =>
    api.post('/planner/allocation-advice', {
      timing_score: timingScore,
      danger_score: dangerScore,
      hero_capital: capital,
    }),
  goalPlanner: (target: number, years: number, currentMonthly = 0) => {
    const targetDate = new Date()
    targetDate.setFullYear(targetDate.getFullYear() + years)
    return api.post('/planner/goal', {
      name: 'Investment Goal',
      target_corpus: target,
      target_date: targetDate.toISOString().split('T')[0],
      current_corpus: currentMonthly * 12,
    })
  },
  sipRecommendation: (monthly: number, code = 122640) =>
    api.get('/planner/sip-recommendation', { params: { monthly_amount: monthly, scheme_code: code } }),
  taxPack: (lots: any[] = [], redemptions: any[] = []) => {
    const now = new Date()
    const fyStart = now.getMonth() >= 3 ? now.getFullYear() : now.getFullYear() - 1
    const fyLabel = `${fyStart}-${String(fyStart + 1).slice(-2)}`
    return api.post('/planner/tax-pack', {
      purchase_lots: lots,
      lots,
      redemptions,
      financial_year: fyLabel,
    })
  },
  taxPackCSV: () =>
    api.get('/planner/tax-pack?format=csv', { responseType: 'blob' }),
  valueAveraging: (code: number, targetGrowth: number, currentVal: number, baseSip: number) =>
    api.get(`/planner/value-averaging/${code}`, {
      params: {
        monthly_target_growth: targetGrowth,
        current_portfolio_value: currentVal,
        base_monthly_sip: baseSip,
      },
    }),
  getSavedPlan: () => api.get('/planner/saved-plan'),
  savePlan: (capital: number, planData: any) =>
    api.post('/planner/saved-plan', { capital, plan_data: planData }),
  deleteSavedPlan: () => api.delete('/planner/saved-plan'),
  getSavedGoals: () => api.get('/planner/saved-goals'),
  saveGoalPlan: (goalData: any) => api.post('/planner/saved-goals', goalData),
  deleteSavedGoal: (goalId: string) => api.delete(`/planner/saved-goals/${goalId}`),
}

// ── Portfolio ────────────────────────────────────────────────────────
export const portfolioAPI = {
  uploadCAS: (file: File, panLast4 = '') => {
    const fd = new FormData()
    fd.append('file', file)
    if (panLast4) fd.append('pan_last4', panLast4)
    return api.post('/portfolio/upload-cas', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  holdings: () => api.get('/portfolio/holdings'),
  addHolding: (holding: any) => api.post('/portfolio/holdings', holding),
  deleteHolding: (schemeCode: number) => api.delete(`/portfolio/holdings/${schemeCode}`),
  syncBackup: (holdings: any[]) => api.post('/portfolio/sync-backup', { holdings }),
  xray: (holdings: any[]) => api.post('/portfolio/xray', holdings),
}

// ── Alerts ───────────────────────────────────────────────────────────
export const alertsAPI = {
  getSettings: () => api.get('/alerts/settings'),
  saveSettings: (data: object) => api.post('/alerts/settings', data),
  getFeed: () => api.get('/alerts/feed'),
  refreshAlerts: () => api.post('/alerts/refresh'),
  deleteAlert: (id: string) => api.delete(`/alerts/${id}`),
  clearAll: () => api.delete('/alerts'),
}

// ── User State & Universal Cloud Sync ────────────────────────────────
export const userAPI = {
  getState: () => api.get('/user/state'),
  syncState: (data: {
    holdings?: any[]
    watchlist?: any[]
    saved_goals?: any[]
    saved_investment_plan?: any
    alert_preferences?: any
  }) => api.post('/user/sync', data),
  getWatchlist: () => api.get('/user/watchlist'),
  saveWatchlist: (watchlist: any[]) => api.post('/user/watchlist', { watchlist }),
  getAlertPreferences: () => api.get('/user/alert-preferences'),
  saveAlertPreferences: (prefs: any) => api.post('/user/alert-preferences', prefs),
}
