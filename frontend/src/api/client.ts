const TOKEN_KEY = 'fireflymate_access_token'

export function getAccessToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) || ''
  } catch {
    return ''
  }
}

export function setAccessToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token)
    else localStorage.removeItem(TOKEN_KEY)
  } catch {
    // localStorage 不可用时静默降级
  }
}

export class AuthError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'AuthError'
  }
}

async function req<T>(url: string, options?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((options?.headers as Record<string, string>) || {}),
  }
  const token = getAccessToken()
  if (token) headers['X-Access-Token'] = token

  const res = await fetch(url, { ...options, headers })
  if (res.status === 401) {
    const txt = await res.text().catch(() => '')
    throw new AuthError(txt || '需要访问令牌：请在「系统设置」中填入访问令牌')
  }
  if (!res.ok) {
    const txt = await res.text()
    throw new Error(txt || `HTTP ${res.status}`)
  }
  return res.json()
}

export const api = {
  getStatus: () => req<any>('/api/v1/vehicle/status'),
  triggerPoll: () => req<any>('/api/v1/vehicle/poll', { method: 'POST' }),
  simAction: (mode: string) => req<any>(`/api/v1/simulator/action/${mode}`, { method: 'POST' }),

  getTrips: (limit = 500) => req<any>(`/api/v1/trips?limit=${limit}`),
  getTripsFootprint: (params?: { start_date?: string; end_date?: string; city?: string }) => {
    const qs = new URLSearchParams()
    if (params?.start_date) qs.set('start_date', params.start_date)
    if (params?.end_date) qs.set('end_date', params.end_date)
    if (params?.city) qs.set('city', params.city)
    const query = qs.toString()
    return req<any>(`/api/v1/trips/footprint${query ? `?${query}` : ''}`)
  },
  getTripDetail: (id: number) => req<any>(`/api/v1/trips/${id}`),
  syncTripHistory: () => req<any>('/api/v1/trips/sync-history', { method: 'POST' }),
  getTripSyncStatus: () => req<any>('/api/v1/trips/sync-status'),
  updateTrip: (id: number, body: any) =>
    req<any>(`/api/v1/trips/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteTrip: (id: number) => req<any>(`/api/v1/trips/${id}`, { method: 'DELETE' }),

  getCharges: (chargeType = '') =>
    req<any>(`/api/v1/charges?limit=100${chargeType ? `&charge_type=${chargeType}` : ''}`),
  getChargeDetail: (id: number) => req<any>(`/api/v1/charges/${id}`),
  createCharge: (body: any) =>
    req<any>('/api/v1/charges', { method: 'POST', body: JSON.stringify(body) }),
  importChargeCapture: (raw_text: string) =>
    req<any>('/api/v1/charges/import-capture', { method: 'POST', body: JSON.stringify({ raw_text }) }),
  syncAllCharges: (body?: any) =>
    req<any>('/api/v1/charges/sync-all', { method: 'POST', body: JSON.stringify(body || {}) }),
  getStashStatus: () => req<any>('/api/v1/charges/stash-status'),
  updateCharge: (id: number, body: any) =>
    req<any>(`/api/v1/charges/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteCharge: (id: number) => req<any>(`/api/v1/charges/${id}`, { method: 'DELETE' }),

  getAnalytics: () => req<any>('/api/v1/analytics/overview'),

  getSettings: () => req<any>('/api/v1/settings'),
  saveAdapter: (body: any) =>
    req<any>('/api/v1/settings/adapter', { method: 'PUT', body: JSON.stringify(body) }),
  getBattery: () => req<any>('/api/v1/settings/battery'),
  saveBattery: (body: any) =>
    req<any>('/api/v1/settings/battery', { method: 'PUT', body: JSON.stringify(body) }),
  saveGeocode: (body: any) =>
    req<any>('/api/v1/settings/geocode', { method: 'PUT', body: JSON.stringify(body) }),
  testGeocode: (body: any) =>
    req<any>('/api/v1/settings/geocode/test', { method: 'POST', body: JSON.stringify(body) }),
  testAdapter: (body: any) =>
    req<any>('/api/v1/settings/adapter/test', { method: 'POST', body: JSON.stringify(body) }),
  parseCapture: (raw_text: string) =>
    req<any>('/api/v1/settings/parse-capture', { method: 'POST', body: JSON.stringify({ raw_text }) }),
  saveNotifications: (body: any) =>
    req<any>('/api/v1/settings/notifications', { method: 'PUT', body: JSON.stringify(body) }),
  testNotification: () => req<any>('/api/v1/settings/notifications/test', { method: 'POST' }),
  createGeofence: (body: any) =>
    req<any>('/api/v1/settings/geofences', { method: 'POST', body: JSON.stringify(body) }),
  updateGeofence: (id: number, body: any) =>
    req<any>(`/api/v1/settings/geofences/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteGeofence: (id: number) => req<any>(`/api/v1/settings/geofences/${id}`, { method: 'DELETE' }),
  rotateAccessToken: () => req<any>('/api/v1/settings/access-token/rotate', { method: 'POST' }),
  revealAccessToken: () => req<any>('/api/v1/settings/access-token/reveal'),
}
