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
