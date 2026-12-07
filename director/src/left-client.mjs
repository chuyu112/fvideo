const DEFAULT_BASE = "http://127.0.0.1:18765"

async function request(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: {
      accept: "application/json",
      ...(options.body ? { "content-type": "application/json" } : {}),
      ...(options.headers || {}),
    },
    signal: options.signal || AbortSignal.timeout(options.timeoutMs || 20000),
  })
  const text = await response.text()
  let body = {}
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = { detail: text.slice(0, 500) }
    }
  }
  if (!response.ok) {
    const error = new Error(body.detail || body.error || `左侧返回 HTTP ${response.status}`)
    error.status = response.status
    throw error
  }
  return body
}

export function createHttpLeft(base = process.env.FVIDEO_STUDIO_URL || DEFAULT_BASE) {
  const root = base.replace(/\/$/, "")
  return {
    async query(topic) {
      return request(`${root}/api/v1/studio/director/query?topic=${encodeURIComponent(topic)}`)
    },
    async updateSettings(body) {
      return request(`${root}/api/v1/studio/director/settings`, {
        method: "POST",
        body: JSON.stringify(body),
      })
    },
    async dispatch(body) {
      return request(`${root}/api/v1/studio/director/dispatch`, {
        method: "POST",
        body: JSON.stringify(body),
        timeoutMs: 30000,
      })
    },
    async getBatch(runId) {
      return request(`${root}/api/v1/studio/batches/${encodeURIComponent(runId)}`, { timeoutMs: 10000 })
    },
    async editJob(runId, jobId, body) {
      return request(
        `${root}/api/v1/studio/batches/${encodeURIComponent(runId)}/jobs/${encodeURIComponent(jobId)}`,
        {
          method: "PATCH",
          body: JSON.stringify(body),
          timeoutMs: 15000,
        },
      )
    },
  }
}
