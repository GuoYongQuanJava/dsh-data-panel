import { createHash, randomBytes } from 'node:crypto'
import { execFile, spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rename } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const app = fileURLToPath(new URL('../dashboard/', import.meta.url))
const archive = fileURLToPath(new URL('../vendor/runtime.zip', import.meta.url))
const digest = input => createHash('sha256').update(input).digest('hex')
const runtimeHash = 'b4d7b3485c0e84f8c1226a4e231daad785d6bc1f6f58fa47ae60aa741b649db5'

async function runtime(home) {
  if (process.platform !== 'win32' || process.arch !== 'x64') throw Error('离线环境需要 Windows x64')
  const dir = join(home, 'runtime-' + runtimeHash.slice(0,12))
  const python = join(dir, 'python.exe')
  if (existsSync(python)) return python
  if (digest(await readFile(archive)) !== runtimeHash) throw Error('离线运行环境校验失败，请重新安装插件')
  await mkdir(home, {recursive:true})
  const temp = await mkdtemp(join(home, 'extract-'))
  const shell = join(process.env.SystemRoot, 'System32/WindowsPowerShell/v1.0/powershell.exe')
  await promisify(execFile)(shell, ['-NoProfile','-NonInteractive','-Command',
    '$ErrorActionPreference="Stop"; Add-Type -AssemblyName System.IO.Compression.FileSystem; [IO.Compression.ZipFile]::ExtractToDirectory($env:DASH_ZIP,$env:DASH_OUT)'],
    {windowsHide:true, timeout:120000, env:{...process.env,DASH_ZIP:archive,DASH_OUT:temp}})
  try { await rename(temp,dir) } catch (error) {
    if (!existsSync(python)) throw error
  }
  return python
}

function start(python, config, item, forget) {
  const child = item.child = spawn(python, ['-B','-X','utf8','-c',
    'import runpy,sys; sys.path.insert(0,sys.argv[1]); runpy.run_module("bridge",run_name="__main__")', app],
    {cwd:app, windowsHide:true, stdio:['pipe','pipe','pipe']})
  let stderr = ''
  child.stderr.setEncoding('utf8').on('data', s => { stderr=(stderr+s).slice(-2000) })
  child.stdin.on('error', () => {})
  child.stdin.write(JSON.stringify(config)+'\n')
  return new Promise((resolve,reject) => {
    const timer = setTimeout(() => {
      child.kill()
      reject(Error('分析服务启动超时'))
    }, 90000)
    child.once('error', error => { clearTimeout(timer); forget(); reject(error) })
    child.once('exit', () => {
      clearTimeout(timer)
      forget()
      reject(Error(stderr || '分析服务已退出'))
    })
    createInterface({input:child.stdout}).on('line', url => {
      if (/^http:\/\/127\.0\.0\.1:\d+\/[\w-]+\/$/.test(url)) {
        clearTimeout(timer)
        item.url = url
        resolve(item)
      }
    })
  })
}

export class Workers {
  constructor(home) {
    this.home = home
    this.items = new Map()
    this.timer = setInterval(() => this.sweep(),30000)
    this.timer.unref()
  }

  async ensure({id,root}) {
    if (this.closed || !id) throw Error('服务已关闭或会话不可用')
    const workspace = digest(root ? resolve(root).toLowerCase() : 'session:'+id)
    const key = workspace + ':' + id
    let item = this.items.get(key)
    if (item?.stopping) {
      await item.stopping
      return this.ensure({id,root})
    }
    if (!item) {
      item = {secret:randomBytes(32).toString('hex'),busy:0}
      this.items.set(key,item)
      const forget = () => {
        if (this.items.get(key) === item) this.items.delete(key)
      }
      this.python ??= runtime(this.home).catch(e => {this.python = null; throw e})
      item.ready = this.python.then(python => {
        if (this.closed || this.items.get(key) !== item) throw Error('插件已禁用')
        const db = join(this.home, 'workspaces', workspace, 'history.sqlite3')
        return start(python,{db,root,session:id,secret:item.secret},item,forget)
      }).catch(e => { forget(); throw e })
    }
    item.last = Date.now()
    return item.ready
  }

  async command(scope,data) {
    const item = await this.ensure(scope)
    item.busy++
    try {
      const res = await fetch(item.url+'control', {
        method:'POST', headers:{'content-type':'application/json','x-panel-host':item.secret},
        body:JSON.stringify(data), signal:AbortSignal.timeout(120000)
      })
      const output = await res.json()
      if (!res.ok) throw Error(output.error || '分析失败')
      return output
    } finally { item.last = Date.now(); item.busy-- }
  }

  stop(item) {
    if (!item.child || item.stopping || item.child.exitCode !== null) return
    item.stopping = new Promise(done => {
      const timer = setTimeout(() => item.child.kill(),10000)
      timer.unref()
      item.child.once('exit', () => { clearTimeout(timer); done() })
      item.child.stdin.end()
    })
  }

  sweep(now=Date.now()) {
    for (const item of this.items.values()) {
      if (!item.busy && now-item.last > 300000) this.stop(item)
    }
  }

  dispose() {
    this.closed = true
    clearInterval(this.timer)
    for (const item of this.items.values()) this.stop(item)
  }
}
