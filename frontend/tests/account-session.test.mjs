import test from 'node:test'
import assert from 'node:assert/strict'
import { AccountScope, restoreAccountThread, threadStorageKey } from '../lib/account-session.ts'

const aThread = '10000000-0000-4000-8000-000000000001'
const bThread = '10000000-0000-4000-8000-000000000002'
const storage = (entries) => ({ getItem: (key) => entries[key] ?? null })

test('accounts restore only their own verified thread', async () => {
  const saved = storage({ [threadStorageKey('A')]: aThread, [threadStorageKey('B')]: bThread })
  assert.equal(await restoreAccountThread(saved, 'A', async (id) => id === aThread), aThread)
  assert.equal(await restoreAccountThread(saved, 'B', async (id) => id === bThread), bThread)
})

test('legacy IDs are not adopted by a different account', async () => {
  const saved = storage({ jarvis_thread_id: aThread })
  assert.equal(await restoreAccountThread(saved, 'B', async () => false), null)
  assert.equal(await restoreAccountThread(saved, 'A', async () => true), aThread)
})

test('failed verification does not masquerade as an empty conversation', async () => {
  await assert.rejects(restoreAccountThread(storage({ jarvis_thread_id: aThread }), 'A', async () => { throw new Error('offline') }), /offline/)
})

test('logout, account switch and return reject late work; same-account refresh does not', () => {
  const scope = new AccountScope()
  scope.change('A')
  const oldA = scope.snapshot()
  assert.equal(scope.change('A'), false)
  assert.equal(scope.isCurrent(oldA), true)
  scope.change(null)
  assert.equal(scope.isCurrent(oldA), false)
  scope.change('B')
  assert.equal(scope.isCurrent(oldA), false)
  scope.change('A')
  assert.equal(scope.isCurrent(oldA), false)
})
