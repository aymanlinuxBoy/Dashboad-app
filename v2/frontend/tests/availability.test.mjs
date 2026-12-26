// Run with node --test tests/availability.test.mjs on Node 22.18+.
import test from 'node:test'
import assert from 'node:assert/strict'
import { nodeRingUp, summarizeCluster } from '../src/availability/availabilityData.ts'
import { createAvailabilityPdf } from '../src/availability/availabilityPdf.ts'

const updatedAt = '2026-12-20T12:00:00Z'
const window = { start: '2026-12-13T12:00:00Z', end: updatedAt, days: 7 }
const emptyNode = { node: 'worker-1', uptimeSeconds: 0, downtimeSeconds: 0, noDataSeconds: 604800, uptimePct: null, reboots: 0 }
const data = { nodes: [emptyNode], warning: null, errors: {}, updatedAt, window }

test('node rings show observed uptime, distinguish missing samples and flag NotReady', () => {
  const partial = { ...emptyNode, uptimeSeconds: 900, downtimeSeconds: 300, noDataSeconds: 603600 }
  assert.equal(nodeRingUp(partial, false), 75)
  assert.equal(nodeRingUp(partial, true), 0)
  assert.equal(nodeRingUp(emptyNode, false), null)
  assert.equal(nodeRingUp({ ...emptyNode, uptimeSeconds: 604800, noDataSeconds: 0 }, false), 100)
  assert.equal(nodeRingUp({ ...emptyNode, downtimeSeconds: 604800, noDataSeconds: 0 }, false), 0)
})

test('cluster uptime excludes missing samples and weights nodes by observed seconds', () => {
  const report = summarizeCluster('downstream', { ...data, nodes: [
    emptyNode,
    { ...emptyNode, node: 'worker-2', uptimeSeconds: 900, noDataSeconds: 603900, uptimePct: 100 },
    { ...emptyNode, node: 'worker-3', downtimeSeconds: 100, noDataSeconds: 604700, uptimePct: 0, reboots: 2 },
  ] }, { updatedAt, errors: {}, nodes: [{ name: 'worker-2', ready: false }] })
  assert.equal(report.clusterUp, 90)
  assert.equal(report.totals.down, 100)
  assert.equal(report.reboots, 2)
  assert.ok(report.notReady.has('worker-2'))
})

test('a single-cluster PDF supports missing samples and partial Kubernetes results', () => {
  const report = summarizeCluster('upstream', data, { updatedAt, errors: { nodes: 'Permission denied' }, nodes: [] })
  assert.equal(report.clusterUp, null)
  assert.equal(report.statusError, 'Permission denied')
  const doc = createAvailabilityPdf([report], 'kubernetes', '7', new Date(updatedAt))
  assert.equal(doc.getNumberOfPages(), 1)
  assert.ok(doc.output().startsWith('%PDF-'))
})

test('a long report paginates and still includes the unavailable cluster', () => {
  const nodes = Array.from({ length: 80 }, (_, i) => ({ ...emptyNode, node: 'worker-' + i }))
  const large = summarizeCluster('downstream', { ...data, nodes, warning: 'Retention limited' })
  const unavailable = summarizeCluster('upstream', undefined, undefined, 'Prometheus unavailable')
  const pages = reports => createAvailabilityPdf(reports, 'vm', '7', new Date(updatedAt)).getNumberOfPages()
  const count = pages([large])
  assert.ok(count > 1)
  assert.equal(pages([large, unavailable]), count + 1)
})

test('unknown readiness does not override observed uptime in the dashboard or PDF', () => {
  const node = { ...emptyNode, uptimeSeconds: 3600, uptimePct: 100 }
  const report = summarizeCluster('downstream', { ...data, nodes: [node] }, {
    updatedAt, errors: {}, nodes: [{ name: node.node, ready: false, readyCondition: 'Unknown' }],
  })
  assert.equal(report.readiness.get(node.node), 'Unknown')
  assert.equal(report.notReady.size, 0)
  assert.equal(nodeRingUp(node, report.notReady.has(node.node)), 100)
  const doc = createAvailabilityPdf([report], 'vm', '7', new Date(updatedAt))
  const cells = doc.lastAutoTable.body[0].cells
  assert.deepEqual(cells[1].text, ['Unknown'])
  assert.deepEqual(cells[2].text, ['100.00%'])
})

test('a refresh failure invalidates previous readiness without erasing uptime samples', () => {
  const snapshot = { updatedAt, errors: {}, nodes: [{ name: 'worker-1', ready: false }] }
  for (const report of [
    summarizeCluster('downstream', data, snapshot, undefined, 'Timeout'),
    summarizeCluster('downstream', data, { ...snapshot, errors: { nodes: 'Forbidden' } }),
  ]) {
    assert.equal(report.statusAt, undefined)
    assert.equal(report.readiness.size, 0)
    assert.equal(report.notReady.size, 0)
    assert.equal(report.data, data)
  }
})
