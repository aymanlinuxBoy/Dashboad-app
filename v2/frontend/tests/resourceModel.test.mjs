import { test } from 'node:test'
import assert from 'node:assert/strict'
import { resourceKey, sections, selectedResource, visibleResources } from '../src/kubernetes/resourceModel.ts'

const web = { name: 'web', namespace: 'lab', uid: 'a', status: 'Ready', created: '2026-12-01', details: { Node: 'gpu-4' } }
const api = { ...web, name: 'api', uid: 'b', status: 'Pending', created: '2026-12-03', details: {} }
const other = { ...web, namespace: 'other', uid: 'c', created: null }

test('group discovery keeps built-ins in menu order and recognizes custom API groups', () => {
  const pod = { kind: 'Pod', id: 'pods', version: 'v1' }
  const node = { kind: 'Node', id: 'nodes', version: 'v1' }
  const widget = { kind: 'Widget', id: 'widgets.example.org', version: 'example.org/v1' }
  const types = [widget, pod, node]
  assert.deepEqual([...sections(types, '')], [
    ['Cluster', [node]], ['Workloads', [pod]], ['example.org', [widget]],
  ])
  assert.deepEqual([...sections(types, '  WORKloads ')], [['Workloads', [pod]]])
  assert.deepEqual([...sections(types, 'widget')], [['example.org', [widget]]])
})

test('filtering and sorting preserve the cached collection and put missing dates last', () => {
  const rows = Object.freeze([other, web, api])
  assert.deepEqual(visibleResources(rows, '', 'created'), [api, web, other])
  assert.deepEqual(visibleResources(rows, '  Gpu-4 ', 'namespace'), [web, other])
  assert.deepEqual(visibleResources(rows, 'pending', 'name'), [api])
  assert.deepEqual(visibleResources(rows, 'lab', 'name'), [api, web])
})

test('health links require the exact namespace and name, including when the workload disappears', () => {
  const target = { id: 'deployments.apps', namespace: 'lab', name: 'web' }
  const similar = { ...web, name: 'web-worker', uid: 'd' }
  assert.equal(selectedResource([other, similar, web], '', target), web)
  assert.equal(selectedResource([other, similar], '', target), undefined)
  assert.equal(selectedResource([similar, web], 'd', target), similar)
})

test('selection follows the UID through a refresh and falls back to a namespaced key if absent', () => {
  const refreshed = { ...web, status: 'Pending' }
  assert.equal(selectedResource([api, refreshed], resourceKey(web), null), refreshed)
  assert.equal(resourceKey({ ...web, uid: null }), 'lab/web')
  assert.equal(selectedResource([api], 'gone', null), api)
  assert.equal(selectedResource([], '', null), undefined)
})

test('incomplete pages allow explicit and health selections without opening a temporary first row', () => {
  const target = { id: 'deployments.apps', namespace: 'lab', name: 'web' }
  assert.equal(selectedResource([api], '', null, false), undefined)
  assert.equal(selectedResource([api], '', target, false), undefined)
  assert.equal(selectedResource([api, web], '', target, false), web)
  assert.equal(selectedResource([api, web], web.uid, null, false), web)
})
