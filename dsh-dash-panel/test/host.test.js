import { test } from 'node:test'
import assert from 'node:assert/strict'
import { existsSync } from 'node:fs'
import { mkdtemp, writeFile, rm } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { once } from 'node:events'
import { setTimeout as wait } from 'node:timers/promises'

test('offline worker, conversation isolation, workspace history, lifecycle', async t => {
  assert.ok(existsSync('lib/service.js'), 'Missing worker service')
  const { Workers } = await import('../lib/service.js')
  const dir = await mkdtemp(join(tmpdir(), 'dash-panel-实验-'))
  t.after(() => rm(dir,{recursive:true,force:true,maxRetries:3}))
  const workers = new Workers(dir)
  t.after(() => workers.dispose())
  assert.equal(workers.items.size, 0)
  const first = { id:'a', root:dir }, second = { id:'b', root:dir }
  const [a,b] = await Promise.all([workers.ensure(first), workers.ensure(first)])
  assert.equal(a.url,b.url)
  assert.equal((await fetch(new URL('/',a.url))).status,404)
  assert.equal((await fetch(a.url)).status,200)
  assert.equal((await fetch(a.url+'control',{method:'POST'})).status,403)
  const path = 'test.acmi'
  await writeFile(join(dir,path),'FileType=text/acmi/tacview\nFileVersion=2.2\n#0\nA01,T=120|31|10\n#1\nA01,T=121|32|20\n')
  assert.equal((await workers.command(first,{action:'load',path})).points,2)
  assert.equal((await workers.command(second,{action:'history'})).length,1)
  await assert.rejects(workers.command(second,{action:'summary'}),/加载/)
  assert.equal((await workers.command(first,{action:'summary'})).filename,path)
  workers.sweep(Date.now()+360000)
  assert.equal(workers.items.size,2,'must keep workers tracked until child exit')
  const resumed = await workers.ensure(first)
  assert.equal(a.child.exitCode,0)
  assert.notEqual(a.child.pid,resumed.child.pid)
  assert.equal((await workers.command(first,{action:'summary'})).points,2)
  const exits = [...workers.items.values()].map(item => once(item.child,'exit'))
  workers.dispose()
  await Promise.race([Promise.all(exits),wait(5000,null,{ref:false}).then(()=>assert.fail('worker still running'))])
  await assert.rejects(workers.ensure(first))
})

test('DSH mounts independent tool and endpoint, no agent-selected session or arbitrary file access', async () => {
  assert.ok(existsSync('lib/index.js'), 'Missing host')
  const { apply } = await import('../lib/index.js')
  const cleanup = []
  let tool, route
  const ctx = {
    tools:{register(t){ tool=t }},
    webServer:{register(r){route=r}},
    sessions:{get(){return null}},
    effect(fn){cleanup.push(fn())},
  }
  apply(ctx)
  assert.equal(route.path,'/dash-panel/api')
  assert.equal(tool.name,'dash_panel')
  await assert.rejects(tool.execute({action:'summary',sessionId:'a'},{}),/会话/)
  for (const fn of cleanup) fn?.()
})
