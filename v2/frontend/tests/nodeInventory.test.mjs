import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nodeInventory, readiness } from '../src/nodes/nodeInventory.ts'

const node = { name: 'worker', ready: true, cpuPct: 0, memPct: 58, pods: 0, maxPods: 110, gpus: 1, gpuProduct: 'Tesla-K80' }

test('nodes and allocatable GPUs are available from Kubernetes alone', () => {
  assert.deepEqual(nodeInventory({ nodes: [node], errors: {} }), [{ ...node, readiness: 'Ready' }])
  assert.equal(readiness({ ready: false }), 'NotReady')
  assert.equal(readiness({ ...node, readyCondition: 'Unknown' }), 'Unknown')
})

test('a partial snapshot distinguishes failed measurements from genuine zeroes', () => {
  const nodes = [node]
  const [noPods] = nodeInventory({ nodes, errors: { pods: 'Forbidden' } })
  assert.equal(noPods.pods, null)
  assert.equal(noPods.cpuPct, 0)
  const [noMetrics] = nodeInventory({ nodes, errors: { nodeMetrics: 'Timeout' } })
  assert.equal(noMetrics.pods, 0)
  assert.equal(noMetrics.cpuPct, null)
  assert.equal(noMetrics.memPct, null)
  assert.equal(noMetrics.readiness, 'Ready')
  assert.equal(noMetrics.gpus, 1)
})

test('a failed node list is different from an empty cluster', () => {
  assert.equal(nodeInventory({ nodes: [], errors: { nodes: 'Forbidden' } }), undefined)
  assert.deepEqual(nodeInventory({ nodes: [], errors: {} }), [])
})
