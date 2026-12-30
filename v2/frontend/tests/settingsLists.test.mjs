import { test } from 'node:test'
import assert from 'node:assert/strict'
import { matchingEnvironments, userPage } from '../src/settingsLists.ts'

const users = [
  { username: 'Alex', role: 'write', enabled: true },
  { username: 'Alexandra', role: 'admin', enabled: true },
  { username: 'Alexis', role: 'write', enabled: false },
]

test('user search combines role and status before pagination', () => {
  assert.deepEqual(userPage(users, ' ALex ', 'write', 'disabled', 0, 1),
    { start: 0, total: 1, rows: [users[2]] })
  assert.deepEqual(userPage(users, 'alex', 'admin', 'disabled', 0, 10),
    { start: 0, total: 0, rows: [] })
})

test('a shorter directory returns the last populated page after refresh', () => {
  assert.deepEqual(userPage(users, '', '', '', 1, 2), { start: 2, total: 3, rows: [users[2]] })
  assert.deepEqual(userPage(users.slice(0, 2), '', '', '', 1, 2),
    { start: 0, total: 2, rows: users.slice(0, 2) })
})

const sites = [
  { id: 'lab', name: 'Research', location: 'AWS', clusters: { workers: 'Training', batch: 'Jobs' } },
  { id: 'local', name: 'Local lab', location: null, clusters: { rke2: 'Training' } },
]
const targets = { workers: { platform: 'EKS' }, batch: { platform: 'Slurm' } }

test('an environment match keeps all its clusters, a platform match only keeps matching rows', () => {
  const all = matchingEnvironments(sites, targets, ' Research ', '')
  assert.deepEqual(all[0].clusters, Object.entries(sites[0].clusters))
  const subset = matchingEnvironments(sites, targets, 'slurm', '')
  assert.deepEqual(subset, [{ env: sites[0], clusters: [['batch', 'Jobs']] }])
})

test('infrastructure filters intersect cluster search and profile entries default to Kubernetes', () => {
  assert.equal(matchingEnvironments(sites, targets, 'training', 'AWS').length, 1)
  assert.deepEqual(matchingEnvironments(sites, targets, 'kubernetes', ''),
    [{ env: sites[1], clusters: [['rke2', 'Training']] }])
  assert.deepEqual(matchingEnvironments(sites, targets, 'rke2', 'AWS'), [])
})
