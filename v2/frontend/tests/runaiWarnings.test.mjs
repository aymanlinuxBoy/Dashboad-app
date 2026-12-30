import { test } from 'node:test'
import assert from 'node:assert/strict'
import { warningGroups, warningTitle } from '../src/runai/warnings.ts'

test('one Run:ai outage groups the list and the metrics even with projects open', () => {
  const error = 'Run:ai returned HTTP 503'
  const errors = { nodes: error, workloads: error, projectQuota: error }
  const groups = warningGroups(errors, error, errors)
  assert.equal(groups.size, 1)
  assert.deepEqual(groups.get(error), ['nodes', 'workloads', 'projectQuota', 'workload list'])
  assert.equal(warningTitle(error), 'Run:ai service unavailable (HTTP 503)')
  assert.equal(warningGroups({}).size, 0)
})

test('distinct failures and stale values remain visible', () => {
  const stale = 'Run:ai returned HTTP 503 (showing the last successful value)'
  const groups = warningGroups({ nodes: stale }, 'Permission denied', { projectQuota: 'Timeout' })
  assert.equal(groups.size, 3)
  assert.equal(warningTitle(stale), stale)
  assert.deepEqual(groups.get('Timeout'), ['projects · projectQuota'])
})
