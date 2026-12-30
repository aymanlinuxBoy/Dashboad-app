import { test } from 'node:test'
import assert from 'node:assert/strict'
import { capabilities, panelEnabled } from '../src/capabilities.ts'
import { summarizeCluster } from '../src/availability/availabilityData.ts'

test('an older API keeps both views and all integration panels', () => {
  const flags = capabilities({})
  assert.equal(flags.alertmanager, true)
  assert.deepEqual(flags.clusters, ['downstream', 'upstream'])
  for (const id of ['runai', 'gpu', 'availability', 'logs']) assert.ok(panelEnabled(id, flags))
})

test('one CPU-only connection has no management, GPU, Loki or Run:ai targets', () => {
  const flags = capabilities({
    runaiEnabled: false, gpuEnabled: false, availabilityEnabled: false, logsEnabled: false, alertmanagerEnabled: false,
    environment: { id: 'lab', name: 'Lab', clusters: { downstream: 'Workers' } },
  })
  assert.deepEqual(flags.clusters, ['downstream'])
  assert.equal(flags.alertmanager, false)
  for (const id of ['runai', 'gpu', 'availability', 'availability-downstream', 'logs']) {
    assert.equal(panelEnabled(id, flags), false)
  }
  for (const id of ['pods', 'overview', 'kubernetes']) assert.ok(panelEnabled(id, flags))
})

test('reports use the configured cluster display name', () => {
  const report = summarizeCluster('downstream', undefined, undefined, undefined, undefined, 'Lab workers')
  assert.equal(report.title, 'Lab workers')
})

test('team roles restrict controls and preserve the configured target limits', () => {
  const flags = { keycloakEnabled: true, ruleClusters: ['downstream'] }
  for (const role of ['read', 'write', 'admin']) {
    const caps = capabilities({ ...flags, role })
    assert.equal(caps.administration, role === 'admin')
    for (const id of ['terminal', 'pod-shell', 'datasources']) assert.equal(panelEnabled(id, caps), role === 'admin')
    assert.equal(panelEnabled('alert-rules', caps), role !== 'read')
    assert.equal(panelEnabled('alert-rules', capabilities({ ...flags, role }, 'upstream')), false)
    assert.ok(panelEnabled('promql', caps))
  }
  assert.equal(capabilities(flags).admin, false)
  assert.equal(capabilities({}).administration, false)
})

test('access follows each assigned cluster and hides installation-wide diagnostics', () => {
  const flags = { keycloakEnabled: true, role: 'write', clusterRoles: { downstream: 'write', upstream: 'read' } }
  const workers = capabilities(flags, 'downstream')
  const management = capabilities(flags, 'upstream')
  assert.equal(workers.rules, true)
  assert.equal(management.rules, false)
  assert.equal(panelEnabled('status', workers), false)
  assert.equal(panelEnabled('terminal', management), false)
})

test('registration and integration controls follow the selected target', () => {
  const environment = { id: 'mixed', name: 'Mixed', defaultCluster: 'gpu', clusters: { gpu: 'GPU', aws: 'EKS', jobs: 'HPC' } }
  const targets = {
    aws: { platform: 'EKS', capabilities: ['Pods', 'Nodes'] },
    jobs: { platform: 'Slurm', capabilities: ['Slurm', 'DCGM', 'Jobs'] },
  }
  const flags = { environment, targets, registrationEnabled: true }
  const aws = capabilities(flags, 'aws')
  assert.equal(aws.registration, true)
  assert.equal(aws.administration, false)
  for (const id of ['terminal', 'logs', 'runai', 'promql', 'availability', 'storage', 'network']) {
    assert.equal(panelEnabled(id, aws), false, id)
  }
  assert.equal(panelEnabled('kubernetes', aws), true)
  const jobs = capabilities({ ...flags, role: 'read' }, 'jobs')
  assert.equal(jobs.registration, false)
  assert.equal(panelEnabled('slurm-jobs', jobs), true)
  assert.equal(panelEnabled('slurm-partitions', jobs), false)
  assert.equal(panelEnabled('slurm-jobs', aws), false)
  for (const id of ['pods', 'kubernetes', 'nodes', 'network', 'storage', 'logs']) assert.equal(panelEnabled(id, jobs), false, id)
  for (const id of ['overview', 'gpu', 'promql']) assert.equal(panelEnabled(id, jobs), true, id)
})
