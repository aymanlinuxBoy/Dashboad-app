import { test } from 'node:test'
import assert from 'node:assert/strict'
import { clusterInventory } from '../src/overview/clusterInventory.ts'

const job = { id:'job1', name:'one', phase:'Running', gpuRequested:null, projectName:'alpha' }
const pod = { workloadId:'job1', namespace:'alpha', name:'pod1', gpuRequest:1, node:'node-a' }

test('include fractional, pending and stopped GPU jobs, plus one record per job with GPU pods', () => {
  const records = [
    job, { ...job, id:'job2', gpuRequested:0.2, phase:'Stopped' },
    { ...job, id:'job3', gpuRequested:1, phase:'Pending' }, { ...job, id:'cpu', gpuRequested:0 },
  ]
  const data = clusterInventory({ records, pods:[pod, { ...pod, name:'pod2' }] })
  assert.deepEqual(data.jobs.map(j => j.id), ['job1','job3','job2'])
  assert.equal(data.jobs[0].pods.length, 2)
  assert.equal(data.jobs[1].pods.length, 0)
  assert.equal(data.projects[0].gpuWorkloads, 3)
  assert.equal(data.projects[0].total, 4)
})

test('project list includes idle projects, projects with no quota and explicit zero quotas', () => {
  const zero = { current: { GPU_QUOTA:0 } }
  const { projects } = clusterInventory({ records:[job], quota:{ beta:zero } })
  assert.equal(projects.length, 2)
  assert.equal(projects[0].quota, undefined)
  assert.equal(projects[1].total, 0)
  assert.equal(projects[1].quota.current.GPU_QUOTA, 0)
  assert.equal(projects[1].quota.current.GPU_ALLOCATION, undefined)
})

test('GPU node list merges inventories by exact name and keeps nodes present in only one source', () => {
  const kubeNodes = [{name:'cpu',gpus:0},{name:'gpu-a',gpus:1},{name:'gpu-b',gpus:2}]
  const runaiNodes = [{name:'gpu-a',gpuCount:2},{name:'gpu-c',gpuCount:1},{name:'cpu',gpuCount:0}]
  const { nodes } = clusterInventory({ kubeNodes, runaiNodes })
  assert.deepEqual(nodes.map(n => n.name), ['gpu-a','gpu-b','gpu-c'])
  assert.equal(nodes[0].kube.gpus, 1)
  assert.equal(nodes[0].runai.gpuCount, 2)
  assert.equal(nodes[2].kube, undefined)
})

test('missing inventories stay distinct from successful empty lists', () => {
  const missing = clusterInventory({})
  const empty = clusterInventory({ records:[], quota:{}, kubeNodes:[], allPods:[] })
  for (const key of ['jobs','nodes','projects','allPods']) {
    assert.equal(missing[key], undefined)
    assert.deepEqual(empty[key], [])
  }
})
