// Typed access to the FastAPI backend. Errors from the backend arrive as {"error": "..."} with a
// non-200 status; they are turned into ApiError so the UI can show the backend's own message.

export type Cluster = 'downstream' | 'upstream'

// Any 401 from the backend means the session ended. App listens for this and shows the sign-in form.
export const SIGNED_OUT_EVENT = 'dashboard:signed-out'

function announceIfSignedOut(response: Response) {
  if (response.status === 401) window.dispatchEvent(new Event(SIGNED_OUT_EVENT))
}

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

export async function getJson<T>(path: string, params: Record<string, string> = {}, signal?: AbortSignal): Promise<T> {
  const query = new URLSearchParams(params).toString()
  const response = await fetch(query ? `${path}?${query}` : path, { signal })
  announceIfSignedOut(response)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const message = body && typeof body.error === 'string' ? body.error : `Request failed (${response.status})`
    throw new ApiError(message, response.status)
  }
  return body as T
}

export async function postJson<T>(path: string, payload: unknown): Promise<T> {
  const response = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  })
  announceIfSignedOut(response)
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    const message = body && typeof body.error === 'string' ? body.error : `Request failed (${response.status})`
    throw new ApiError(message, response.status)
  }
  return body as T
}

// Shape of GET /api/namespaces, copied from the backend response (checked against a live call).
export type NamespaceResponse = {
  namespaces: string[]
  updatedAt: string
}

// Shape of GET /api/workloads-health. Checked against a live response from both clusters.
export type Severity = 'critical' | 'warning' | 'info' | null

export type WhPod = {
  namespace: string
  name: string
  node: string | null
  phase: string | null
  restarts: number
  severity: Severity
  reasons: string[]
}

export type WhWorkload = {
  namespace: string
  kind: string
  name: string
  desired: number
  current: number
  updated: number
  rollout: string | null
  severity: Severity
  pods: WhPod[]
}

export type WhWarning = {
  namespace: string
  kind: string
  workload: string
  pod: string
  severity: Severity
  reasons: string[]
}

export type WorkloadHealth = {
  workloads: WhWorkload[]
  namespaces: string[]
  notFound: string[]
  errors: Record<string, string>
  warnings: WhWarning[]
  configError: string | null
  updatedAt: string
}

// Shape of GET /api/collector, the background collector's status.
export type CollectorJob = {
  name: string
  intervalSeconds: number
  lastOkAt: number | null  // seconds since the epoch (Unix time)
  lastError: string | null // exception type only
}

export type CollectorStatus = {
  enabled: boolean
  idleSeconds?: number
  active?: boolean
  jobs?: CollectorJob[]
}

// Write requests (POST, DELETE). Errors use the same {"error": "..."} shape as getJson.
export async function sendJson<T>(method: 'POST' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const message = data && typeof data.error === 'string' ? data.error : `Request failed (${response.status})`
    throw new ApiError(message, response.status)
  }
  return data as T
}

// Data sources added in the UI. The URL is shown as entered; credentials are refused by the backend.
export type DataSource = { id: string; name: string; url: string }

// Shape of POST /api/query (a PromQL query_range, through the backend).
export type QuerySeries = { labels: Record<string, string>; points: [number, number][] }
export type QueryResult = {
  source: string
  expr: string
  start: number
  end: number
  step: number
  series: QuerySeries[]
  truncated: boolean
  updatedAt: string
}
