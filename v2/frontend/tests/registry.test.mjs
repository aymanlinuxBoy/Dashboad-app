import { test } from 'node:test'
import assert from 'node:assert/strict'
import { capabilities, panelEnabled } from '../src/capabilities.ts'
import { clusterCounts, clusterTotals } from '../src/overview/clusterCounts.ts'

const flags = {
  environment: { id: 'aws-prod', name: 'AWS Production', defaultCluster: 'ai',
    clusters: { apps: 'Applications', ai: 'Training', infra: 'Infrastructure' } },
  gpuClusters: ['ai', 'infra'], rulesEnabled: false, terminalEnabled: false,
}

test('registry uses the named default and isolates site integrations and GPU targets', () => {
  const primary = capabilities(flags)
  assert.equal(primary.cluster, 'ai')
  assert.deepEqual(primary.clusters, ['apps', 'ai', 'infra'])
  assert.ok(primary.runai && primary.gpu && primary.alertmanager)
  const apps = capabilities(flags, 'apps')
  assert.equal(apps.cluster, 'apps')
  for (const id of ['gpu', 'terminal', 'pod-shell', 'alert-rules', 'runai', 'availability-downstream']) {
    assert.equal(panelEnabled(id, apps), false)
  }
  assert.equal(apps.alertmanager, false)
  assert.ok(capabilities(flags, 'infra').gpu)
})

test('the alert rule editor follows the allowed cluster when switching', () => {
  const site = { ...flags, rulesEnabled: true, ruleClusters: ['ai'] }
  assert.equal(panelEnabled('alert-rules', capabilities(site)), true)
  assert.equal(panelEnabled('alert-rules', capabilities(site, 'infra')), false)
})

function inventory(pods, gpus, errors = {}) {
  return clusterCounts({ errors, nodes: [{ name: 'worker', ready: true, gpus }], allPods: Array(pods) })
}

test('AWS inventory combines pods and allocatable GPUs even when node names overlap', () => {
  const totals = clusterTotals([inventory(30, 10), inventory(30, 0), inventory(20, 0)])
  assert.deepEqual(totals, { nodes: 3, ready: 3, pods: 80, gpus: 10 })
})

test('an incomplete cluster never contributes a fake zero', () => {
  const partial = inventory(0, 0, { pods: 'Forbidden' })
  assert.deepEqual(clusterTotals([inventory(30, 10), partial]), { nodes: 2, ready: 2, gpus: 10, pods: undefined })
  assert.equal(clusterTotals([inventory(30, 10), clusterCounts()]).gpus, undefined)
  assert.equal(clusterTotals([inventory(0, 0)]).gpus, 0)
})
