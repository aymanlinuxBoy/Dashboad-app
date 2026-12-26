import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ApiError, getJson, sendJson, SIGNED_OUT_EVENT } from '../src/api.ts'
import { workloadDuration } from '../src/runai/workloadDuration.ts'

test('GET, POST and DELETE notify the app when the session expires', async t => {
  const events = new EventTarget()
  const original = globalThis.window
  globalThis.window = events
  t.after(() => {
    if (original === undefined) delete globalThis.window
    else globalThis.window = original
  })
  let expired = 0
  events.addEventListener(SIGNED_OUT_EVENT, () => { expired++ })
  t.mock.method(globalThis, 'fetch', async () => Response.json({ error: 'Sign in required.' }, { status: 401 }))
  for (const request of [
    () => getJson('/api/metrics'),
    () => sendJson('POST', '/api/query', { expr: 'up' }),
    () => sendJson('DELETE', '/api/datasources/test'),
  ]) {
    await assert.rejects(request, e => e instanceof ApiError && e.status === 401 && e.message === 'Sign in required.')
  }
  assert.equal(expired, 3)
})

test('failed requests retain the HTTP status when the gateway returns HTML', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('<html>Unavailable</html>', { status: 502 }))
  await assert.rejects(() => getJson('/api/gpu'), { status: 502, message: 'Request failed (502)' })
})

test('a missing duration differs from a workload that has just started', () => {
  assert.equal(workloadDuration({ runningSeconds: null, pendingSeconds: null }), '—')
  assert.equal(workloadDuration({ runningSeconds: 0, pendingSeconds: 900 }), '0 h 0 m')
  assert.equal(workloadDuration({ runningSeconds: null, pendingSeconds: 3660 }), 'Pending 1 h 1 m')
})
