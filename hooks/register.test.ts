import { expect, test } from 'claude-code/testing'

// the engine beneath the mod: a data folder holding only the files given, python answering `where`
function engine(on: any, files: Record<string, unknown>) {
  let sent = ''
  on('process.run', () => ({ value: { exitCode: 0, stdout: '/data\n', stderr: '' } }))
  on('fs.read', (_: unknown, e: { path: string }) => {
    const name = e.path.split(/[\\/]/).pop()! // the engine resolves /data to a drive path on Windows
    return name in files ? { value: JSON.stringify(files[name]) } : { deny: 'no such file' }
  })
  on('store.get', () => ({ value: undefined }))
  on('prompt.submit', (_: unknown, e: { text: string }) => ((sent = e.text), { text: e.text }))
  return () => sent
}

const summary = { skills: [{ id: 'assemblyai-transcribe', name: 'assemblyai-transcribe', plugin: null, enabled: 1 }] }
const row = (over: object) => ({
  name: 'assemblyai-transcribe', source: 'user', enabled: true, description: '', how: '', summary_zh: '',
  triggers_en: [], triggers_zh: [], natural: [], weak: [], costly: false, ...over,
})

test('a fresh install with only the automatic keywords gets a reminder', async ($, on) => {
  const sent = engine(on, {
    'summary.json': summary,
    'triggers.auto.json': { built: 'x', skills: [row({ weak: ['transcribe', 'speaker', 'speakers'] })] },
  })
  await $.prompt.submit({ wait: true, origin: { kind: 'composer' }, text: 'please transcribe this podcast, one line per speaker' })
  expect(sent()).toContain('/assemblyai-transcribe')
})

test('a hand-made triggers.json replaces the automatic one', async ($, on) => {
  const sent = engine(on, {
    'summary.json': summary,
    'triggers.json': { built: 'x', skills: [row({ natural: ['make subtitles'] })] },
    'triggers.auto.json': { built: 'x', skills: [row({ weak: ['transcribe', 'speaker'] })] },
  })
  await $.prompt.submit({ wait: true, origin: { kind: 'composer' }, text: 'please transcribe this podcast, one line per speaker' })
  expect(sent()).not.toContain('/assemblyai-transcribe')
  await $.prompt.submit({ wait: true, origin: { kind: 'composer' }, text: 'can you make subtitles for this video' })
  expect(sent()).toContain('/assemblyai-transcribe')
})

test('no keyword file at all: the message goes through untouched', async ($, on) => {
  const sent = engine(on, { 'summary.json': summary })
  await $.prompt.submit({ wait: true, origin: { kind: 'composer' }, text: 'please transcribe this podcast, one line per speaker' })
  expect(sent()).toBe('please transcribe this podcast, one line per speaker')
})

test('a hand-made triggers.json without a skills list falls back to the automatic one', async ($, on) => {
  const sent = engine(on, {
    'summary.json': summary,
    'triggers.json': {},
    'triggers.auto.json': { built: 'x', skills: [row({ weak: ['transcribe', 'speaker'] })] },
  })
  await $.prompt.submit({ wait: true, origin: { kind: 'composer' }, text: 'please transcribe this podcast, one line per speaker' })
  expect(sent()).toContain('/assemblyai-transcribe')
})

test("/kitcheck saves Claude's own count of the skill listing for the report", async ($, engineOn) => {
  const on = engineOn as any // the fakes below fill only the fields the mod reads
  const written: Record<string, string> = {}
  on('process.run', () => ({ value: { exitCode: 0, stdout: '/data\n', stderr: '' } }))
  on('store.get', () => ({ value: undefined }))
  on('session.usage', () => ({ value: { startedAt: 0, rateLimits: [], context: { window: 200000, breakdown: {
    skills: { totalSkills: 3, includedSkills: 2, tokens: 90, skillFrontmatter: [{ name: 'polish', source: 'plugin', pluginName: 'impeccable', tokens: 50 }] },
    agents: [{ agentType: 'kit:helper', source: 'plugin', tokens: 100 }],
    mcpTools: [{ name: 'call', serverName: 'plugin_kit_api', tokens: 1000, isLoaded: true }],
  } } } }))
  on('fs.write', (_: unknown, e: { path: string; text: string }) => ((written[e.path.split(/[\\/]/).pop()!] = e.text), { value: {} }))
  await $.command.run({ command: 'kitcheck', args: '' } as any)
  const saved = JSON.parse(written['engine.json'] ?? '{}')
  expect(saved.skills).toEqual({ total: 3, included: 2, tokens: 90, rows: [{ name: 'polish', plugin: 'impeccable', tokens: 50 }] })
  expect(saved.agents).toEqual([{ type: 'kit:helper', source: 'plugin', tokens: 100 }])
  expect(saved.mcp).toEqual([{ server: 'plugin_kit_api', tokens: 1000, loaded: true }])
})

test('a new user gets the report in English; /kitcheck zh switches to Chinese', async ($, engineOn) => {
  const on = engineOn as any
  let stored: unknown
  const runs: string[] = []
  on('process.run', (_: unknown, e: { argv: string[] }) => (runs.push(e.argv.join(' ')), { value: { exitCode: 0, stdout: 'ok\n', stderr: '' } }))
  on('store.get', () => ({ value: stored }))
  on('store.set', (_: unknown, e: { value: unknown }) => ((stored = e.value), { value: undefined }))
  await $.command.run({ command: 'kitcheck', args: '' } as any)
  expect(runs.some(r => r.includes('report --lang en'))).toBe(true)
  await $.command.run({ command: 'myskills', args: 'zh' } as any)
  expect(runs.some(r => r.includes('report --lang zh'))).toBe(true)
})

test('the old /myskills name still gives the report', async ($, engineOn) => {
  const on = engineOn as any
  const runs: string[] = []
  on('process.run', (_: unknown, e: { argv: string[] }) => (runs.push(e.argv.join(' ')), { value: { exitCode: 0, stdout: 'ok\n', stderr: '' } }))
  on('store.get', () => ({ value: undefined }))
  const r = await $.command.run({ command: 'myskills', args: '' } as any)
  expect(runs.some(x => x.includes('report --lang'))).toBe(true)
  expect((r as any).text).toBe('ok')
})
