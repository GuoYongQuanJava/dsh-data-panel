#!/usr/bin/env node
/**
 * 发版工具：把某个插件的当前版本写进 docs/index.json（可选：升版本、提交、推送）。
 *
 * 本地一键发版：
 *   node tools/release.mjs dsh-hello-tools              # 升 patch 版 + 提交 + 改索引 + 推送
 *   node tools/release.mjs dsh-data-panel/package      # 同上
 *   node tools/release.mjs dsh-hello-tools --no-bump   # 版本号已手动升过
 *   node tools/release.mjs dsh-hello-tools --no-push   # 只本地做，不推
 *   node tools/release.mjs dsh-hello-tools --force     # 强行把同版本条目重新指向当前 HEAD
 *
 * CI（GitHub Actions）只写索引，不升版本、不提交、不推送：
 *   node tools/release.mjs dsh-hello-tools --ci        # commit 取 GITHUB_SHA
 *
 * 约定：
 *   - 插件目录里有 package.json，索引文件固定为仓库根的 docs/index.json
 *   - 索引里已有同名插件条目；该条目的第一条版本记录被当作模板复用 url / engines
 */
import { execFileSync } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

const argv = process.argv.slice(2)
const pluginArg = argv.find(argument => !argument.startsWith('--'))
const flags = new Set(argv.filter(argument => argument.startsWith('--')))
const ci = flags.has('--ci')

if (pluginArg === undefined) {
  console.error('usage: node tools/release.mjs <plugin-dir> [--no-bump] [--no-push] [--force] [--ci]')
  process.exit(1)
}

/** Run a command and fail loudly with its own output. */
function run(command, args) {
  try {
    return execFileSync(command, args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] })
  } catch (error) {
    console.error(`✗ ${command} ${args.join(' ')} 失败\n${error.stdout ?? ''}${error.stderr ?? ''}`)
    process.exit(1)
  }
}

/** Read UTF-8 text, dropping a BOM some Windows editors add. */
function readText(path) {
  return readFileSync(path, 'utf8').replace(/^\uFEFF/, '')
}

const repo = run('git', ['rev-parse', '--show-toplevel']).trim()
const pluginDir = resolve(repo, pluginArg)
const pkgPath = join(pluginDir, 'package.json')
const raw = readText(pkgPath)
const pkg = JSON.parse(raw)
const name = pkg.name

// 1. 升 patch 版本（CI 里不升：版本号必须由人决定）
let version = pkg.version
if (!ci && !flags.has('--no-bump')) {
  const parts = version.split('-')[0].split('.').map(Number)
  parts[2] = (parts[2] ?? 0) + 1
  version = parts.join('.')
  writeFileSync(pkgPath, raw.replace(/"version"\s*:\s*"[^"]+"/, `"version": "${version}"`))
  console.log(`version  ${pkg.version} -> ${version}`)
}

// 2. 读索引，确认插件条目存在
const indexRel = 'docs/index.json'
const indexPath = join(repo, indexRel)
const index = JSON.parse(readText(indexPath))
const entry = index.plugins.find(plugin => plugin.name === name)
if (entry === undefined) {
  console.error(`✗ docs/index.json 里没有名为 ${name} 的插件条目`)
  process.exit(1)
}

// 3. 本地模式下提交插件改动（CI 下 HEAD 就是被推送的提交，不需要提交）
const dirty = run('git', ['status', '--porcelain', '--', pluginDir]).trim()
if (!ci) {
  if (dirty === '') {
    console.log('commit   (插件目录无改动，复用 HEAD)')
  } else {
    run('git', ['add', '-A', '--', pluginDir])
    run('git', ['commit', '-m', `release(${name}): v${version}`])
    console.log(`commit   release(${name}): v${version}`)
  }
}

const head = run('git', ['rev-parse', 'HEAD']).trim()
const commit = ci ? (process.env.GITHUB_SHA ?? head) : head
const timestamp = (() => {
  try {
    return Number(run('git', ['show', '-s', '--format=%ct', commit]).trim())
  } catch {
    return Math.floor(Date.now() / 1000)
  }
})()
const pathInRepo = pluginDir.slice(repo.length).replace(/\\/g, '/').replace(/^\//, '')

// 4. 同版本已在索引里：指向同一个提交、或插件内容根本没变，都跳过；
//    内容变了却没升版本号才报错（绝不让一个版本号悄悄换内容）
/** Tree id of this plugin inside a commit, or undefined when that commit is unavailable. */
function pluginTree(sha) {
  const read = () => execFileSync(
    'git', ['rev-parse', `${sha}:${pathInRepo}`],
    { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] },
  ).trim()
  try {
    return read()
  } catch {
    // Shallow CI checkouts do not hold the old commit; fetch just that commit and retry once.
    try {
      execFileSync('git', ['fetch', '--depth=1', 'origin', sha], { stdio: 'ignore' })
      return read()
    } catch {
      return undefined
    }
  }
}

const existing = entry.versions.find(item => item.version === version)
if (existing !== undefined) {
  if (existing.source.commit === commit) {
    console.log(`无需更新：${name}@${version} 已指向 ${commit.slice(0, 12)}。`)
    process.exit(0)
  }
  const before = pluginTree(existing.source.commit)
  const after = pluginTree(commit)
  if (before !== undefined && before === after) {
    console.log(`跳过：${name}@${version} 的插件内容与 ${existing.source.commit.slice(0, 12)} 完全相同（只是仓库其它文件变了）。`)
    process.exit(0)
  }
  if (!flags.has('--force')) {
    const reason = ci
      ? `${name}@${version} 已存在于索引，但插件内容变了、版本号没升（索引里是 ${existing.source.commit.slice(0, 12)}）。` +
        `请改 package.json 的 version 后重推。`
      : `${name}@${version} 已在索引中（${existing.source.commit.slice(0, 12)}），插件内容有变化。` +
        `要发布新内容请升版本号；要强行指向当前 HEAD 加 --force。`
    console.error(`✗ ${reason}`)
    process.exit(1)
  }
}

// 5. 写入/替换索引条目，模板取自该插件已有的第一条版本记录
const template = entry.versions[0]
const next = {
  version,
  publishTimestamp: timestamp,
  source: { ...template.source, commit, path: pathInRepo },
  ...(template.engines === undefined ? {} : { engines: template.engines }),
}
entry.versions = [next, ...entry.versions.filter(item => item.version !== version)]
writeFileSync(indexPath, JSON.stringify(index, null, 2) + '\n')
console.log(`index    ${name} ${version} -> ${commit.slice(0, 12)}`)

// 6. 本地模式：提交索引并推送（CI 模式交给 workflow 的提交步骤）
if (!ci) {
  if (run('git', ['status', '--porcelain', '--', indexRel]).trim() === '') {
    console.log('index    (无变化)')
  } else {
    run('git', ['add', '--', indexRel])
    run('git', ['commit', '-m', `docs: index ${name} v${version}`])
  }
  if (!flags.has('--no-push')) {
    run('git', ['push'])
    console.log('pushed')
  }
}

const url = template.source.url.endsWith('.git') ? template.source.url : `${template.source.url}.git`
console.log(`\nspec     git+${url}#${commit}${next.source.path === undefined ? '' : `&path:/${next.source.path}`}`)
if (!ci) console.log(`现在去插件页「发现」点右上角刷新，即可看到「更新到 ${version}」。`)