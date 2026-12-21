import { test } from 'node:test'
import assert from 'node:assert/strict'
import { deploymentPods } from '../src/kubernetes/deploymentPods.ts'

const row = (uid, controllerUid, namespace = 'app') => ({ namespace, uid, controllerUid, name: 'web-' + uid })
const deployment = row('d')
const sets = [row('original','d'), row('rollout','d'), row('unrelated','other'), row('wrong','d','other')]
const pods = [row('v1','original'), row('v2','rollout'), row('v3','unrelated'), row('v4','wrong'),
  row('v5','original','other'), row('v6'), row('v7','d')]
test('deployment pods include old and new ReplicaSets, exclude unrelated pods and namespaces', () => {
  assert.deepEqual(deploymentPods(deployment,sets,pods).map(x => [x.pod.uid, x.owner]),
    [['v1','web-original'], ['v2','web-rollout']])
})
test('missing owner identities and scaled down workloads return no children', () => {
  assert.deepEqual(deploymentPods(row(null), [row(null,null)], [row('v1',null)]), [])
  assert.deepEqual(deploymentPods(deployment,sets,[]), [])
})
