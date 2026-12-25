import { test } from 'node:test'
import assert from 'node:assert/strict'
import { overviewHealth } from '../src/overview/overviewHealth.ts'
import { capabilities, panelEnabled } from '../src/capabilities.ts'

test('legacy sessions keep panels and disabled providers also hide saved panel variants', () => {
  const disabled = capabilities({ gpuEnabled: false, runaiEnabled: false, availabilityEnabled: false })
  for (const panel of ['gpu', 'runai', 'availability', 'availability-downstream']) {
    assert.equal(panelEnabled(panel, capabilities({})), true)
    assert.equal(panelEnabled(panel, disabled), false)
  }
  assert.equal(panelEnabled('pods', disabled), true)
  assert.equal(panelEnabled('gpu', capabilities({ runaiEnabled: false })), true)
})

test('failed reads report missing coverage, without treating old results as current failures', () => {
  const result = overviewHealth({ nodesFailed: true, healthFailed: true, workloadsFailed: true,
    records: [{ phase: 'Failed' }] })
  assert.equal(result.coverage.length, 3)
  assert.deepEqual(result.failures, [])
})

test('zero ready replicas is critical and pod warnings are grouped with the workload', () => {
  const health = { errors: {}, notFound: [], workloads: [
    { namespace: 'ml', name: 'train', kind: 'Deployment', current: 0, desired: 2 },
    { namespace: 'ml', name: 'idle', kind: 'Deployment', current: 0, desired: 0 },
  ], warnings: [{ namespace: 'ml', workload: 'train', kind: 'Deployment', pod: 'worker',
    severity: 'warning', reasons: ['restarts'] }] }
  const result = overviewHealth({ health, unknown: [{name: 'node1'}] })
  assert.equal(result.failures.length, 1)
  assert.equal(result.failures[0].findings[0].pod, 'worker')
  assert.equal(result.warnings[0].resource, 'node1')
})
