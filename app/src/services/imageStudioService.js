const API_BASE = 'http://localhost:8080/api'

function getAuthHeaders(extra = {}) {
  let token = ''
  try {
    token = localStorage.getItem('jarvis_auth_token') || ''
    if (!token && window.jarvisAPI?.getAuthToken) {
      token = window.jarvisAPI.getAuthToken() || ''
      if (token) localStorage.setItem('jarvis_auth_token', token)
    }
  } catch (e) {
    // ignore storage errors
  }
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  }
}

async function apiJson(path, options = {}) {
  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers: getAuthHeaders({
      'Content-Type': 'application/json',
      ...(options.headers || {}),
    }),
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    const detail = data?.detail
    const msg =
      typeof detail === 'string'
        ? detail
        : detail?.message || `Request failed (${res.status})`
    const err = new Error(msg)
    err.status = res.status
    err.code = detail?.code
    throw err
  }
  return data
}

export const imageStudioService = {
  listModels: (mode) => apiJson(`/image/models${mode ? `?mode=${encodeURIComponent(mode)}` : ''}`),
  listSessions: (limit = 50) => apiJson(`/image/sessions?limit=${limit}`),
  createSession: (payload) => apiJson('/image/sessions/new', { method: 'POST', body: JSON.stringify(payload) }),
  getSession: (sessionId) => apiJson(`/image/sessions/${encodeURIComponent(sessionId)}`),
  deleteSession: (sessionId) => apiJson(`/image/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' }),
  updateSessionState: (sessionId, state) =>
    apiJson(`/image/sessions/${encodeURIComponent(sessionId)}/state`, {
      method: 'PATCH',
      body: JSON.stringify(state),
    }),
  generateImage: (payload) => apiJson('/image/generate', { method: 'POST', body: JSON.stringify(payload) }),
  editImage: (payload) => apiJson('/image/edit', { method: 'POST', body: JSON.stringify(payload) }),
  segmentImage: (payload) => apiJson('/image/segment', { method: 'POST', body: JSON.stringify(payload) }),
  upscaleImage: (payload) => apiJson('/image/upscale', { method: 'POST', body: JSON.stringify(payload) }),
  removeBackground: (payload) => apiJson('/image/remove-bg', { method: 'POST', body: JSON.stringify(payload) }),
  replaceBackground: (payload) => apiJson('/image/replace-bg', { method: 'POST', body: JSON.stringify(payload) }),
  outpaintImage: (payload) => apiJson('/image/outpaint', { method: 'POST', body: JSON.stringify(payload) }),
  uploadImage: async (file, sessionId) => {
    const form = new FormData()
    form.append('file', file)
    if (sessionId) form.append('session_id', sessionId)
    const res = await fetch(`${API_BASE}/image/upload`, {
      method: 'POST',
      headers: getAuthHeaders(),
      body: form,
    })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(data?.detail || `Upload failed (${res.status})`)
    return data
  },
  listLibrary: (params = {}) => {
    const qs = new URLSearchParams(params).toString()
    return apiJson(`/image/library${qs ? `?${qs}` : ''}`)
  },
  toggleFavorite: (assetId) => apiJson(`/image/library/${assetId}/favorite`, { method: 'POST' }),
  deleteAsset: (assetId) => apiJson(`/image/library/${assetId}`, { method: 'DELETE' }),
  getQueue: () => apiJson('/gpu/queue'),
  cancelJob: (jobId) => apiJson(`/gpu/queue/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }),
  pauseJob: (jobId) => apiJson(`/gpu/queue/${encodeURIComponent(jobId)}/pause`, { method: 'POST' }),
  resumeJob: (jobId) => apiJson(`/gpu/queue/${encodeURIComponent(jobId)}/resume`, { method: 'POST' }),
}

export default imageStudioService
