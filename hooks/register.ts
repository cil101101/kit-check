import type { CommandRunResult, EngineInterface, Register } from 'claude-code'

import type { InventoryRow, SkillData } from '../types'
import { findSkill, isExplicit, note, parseLang, parseSwitch, slashFor, type Lang } from './match'

type Dollar = EngineInterface

const PER_SESSION = 3

let dataDir: string | null = null // ~/.claude/kit-check, asked from the script once: the mod can't see the home folder
let triggers: SkillData | null = null
let inventory: InventoryRow[] | null = null
const shown = new Set<string>()

async function readJson<T>($: Dollar, path: string): Promise<T | null> {
  try {
    return JSON.parse((await $.fs.read(path)).replace(/^\uFEFF/, '')) as T
  } catch {
    return null
  }
}

const script = ($: Dollar): string => `${$.plugin.root}/scripts/kitcheck.py`
let py: string | null = null // the interpreter that answered first; macOS and Linux often have only python3

async function python($: Dollar, args: string[], timeoutMs: number) {
  for (const bin of py ? [py] : ['python', 'python3']) {
    try {
      const run = await $.process.run([bin, '-I', script($), ...args], { timeoutMs })
      py = bin
      return run
    } catch {}
  }
  throw new Error('python not found')
}

async function data($: Dollar): Promise<string | null> {
  if (dataDir) return dataDir
  const run = await python($, ['where'], 30000).catch(() => null)
  dataDir = run?.exitCode === 0 ? run.stdout.trim() : null
  return dataDir
}

const remindersOn = async ($: Dollar): Promise<boolean> => (await $.store.get('reminders')) !== false
const langOf = async ($: Dollar): Promise<Lang> => ((await $.store.get('lang')) === 'zh' ? 'zh' : 'en') // English unless the person chose 中文
const pick = (lang: Lang, zh: string, en: string): string => (lang === 'en' ? en : zh)

const report = async ($: Dollar, e: { args: string }): Promise<CommandRunResult> => {
  const arg = e.args.trim().toLowerCase()
  if (arg === 'en' || arg === 'zh') await $.store.set('lang', arg) // /kitcheck en switches the language for good
  const lang = await langOf($)
  await measure($).catch(() => {}) // the report falls back to its own estimate when Claude's figures are missing
  const run = await python($, ['report', '--lang', lang], 120000).catch(() => null)
  if (!run || run.exitCode !== 0) {
    const why = run?.stderr.trim().split('\n').pop() ?? pick(lang, '找不到 python 或掃描程式', 'python or the scanner was not found')
    return { text: pick(lang, `報告沒有產生：${why}（${script($)}）`, `No report: ${why} (${script($)})`) }
  }
  return {
    text: run.stdout.trim(),
    context: [
      `To disable, confirm the list with the user, then run with Bash: ${py ?? 'python'} -I "${script($)}" --lang ${lang} disable <skill or command>…; ` +
        `a whole plugin: disable-plugin <plugin>; undo: restore last; log: history. Plugin skills can't be disabled one by one. ` +
        `"No recorded use" is not "never used": a skill the model read directly is not recorded. Answer the user in ${lang === 'en' ? 'English' : 'Traditional Chinese'}.`,
    ],
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    await $.command.register({ name: 'kitcheck', description: 'What every session carries: skills, plugins, agents, MCP / 技能與外掛報告', argumentHint: '[en|zh]' })
    await $.command.register({ name: 'myskills', description: 'Old name of /kitcheck / /kitcheck 的舊名', argumentHint: '[en|zh]' })
    // record new usage before Claude Code deletes old transcripts; never blocks the session
    python($, ['scan'], 180000)
      .then(() => {
        inventory = null
      })
      .catch(() => {})
    return next(e)
  })

  on('command.run', { command: 'kitcheck' }, report)
  on('command.run', { command: 'myskills' }, report) // old name, kept so habits keep working

  on('prompt.submit', async ($, e, next) => {
    if (e.command || e.isMeta) return next(e)
    const extra = await addition($, e.text).catch(() => '') // a reminder must never break sending a message
    return next(extra ? { ...e, text: e.text + extra } : e)
  })
}

// Claude's own count of the skill listing (local estimate, no request sent), saved for the report to read
async function measure($: Dollar): Promise<void> {
  const dir = await data($)
  const b = (await $.session.usage({ breakdown: 'summary' })).context.breakdown
  if (!dir || !b?.skills) return
  const { skills, slashCommands: cmds } = b
  await $.fs.write(`${dir}/engine.json`, JSON.stringify({
    at: new Date().toISOString(),
    skills: { total: skills.totalSkills, included: skills.includedSkills, tokens: skills.tokens,
      rows: skills.skillFrontmatter.map(r => ({ name: r.name, plugin: r.pluginName ?? null, tokens: r.tokens })) },
    commands: cmds ? { total: cmds.totalCommands, included: cmds.includedCommands, tokens: cmds.tokens } : null,
    agents: (b.agents ?? []).map(a => ({ type: a.agentType, source: a.source, tokens: a.tokens })),
    mcp: (b.mcpTools ?? []).map(t => ({ server: t.serverName, tokens: t.tokens, loaded: t.isLoaded })),
  }))
}

// the text to append to the person's message: a switch confirmation, one reminder line, or nothing
async function addition($: Dollar, text: string): Promise<string> {
  const confirm = (say: string): string =>
    `\n\n[kit-check, not written by the user: confirm in one line on the first line of your reply: "${say}". If the user asked nothing else, that line is the whole reply.]`
  const lang = parseLang(text)
  if (lang) {
    await $.store.set('lang', lang)
    return confirm(pick(lang, '技能提醒和 /kitcheck 報告改用中文', 'Skill reminders and the /kitcheck report are now in English'))
  }
  const flip = parseSwitch(text)
  if (flip) {
    await $.store.set('reminders', flip === 'on')
    const cur = await langOf($)
    return confirm(flip === 'on' ? pick(cur, '技能提醒已打開', 'Skill reminders are on')
      : pick(cur, '技能提醒已關掉（說「打開技能提醒」可以恢復）', 'Skill reminders are off (say "turn on skill reminders" to bring them back)'))
  }
  if (shown.size >= PER_SESSION || !(await remindersOn($))) return ''
  const dir = await data($)
  if (!dir) return ''
  // a hand-made triggers.json wins; otherwise the keywords scan builds from each skill's own description
  // a hand-made file without a skills list (a half-written {}) falls back too, instead of silencing every reminder
  const valid = (d: SkillData | null): SkillData | null => (Array.isArray(d?.skills) ? d : null)
  triggers ??= valid(await readJson<SkillData>($, `${dir}/triggers.json`)) ?? valid(await readJson<SkillData>($, `${dir}/triggers.auto.json`))
  inventory ??= (await readJson<{ skills: InventoryRow[] }>($, `${dir}/summary.json`))?.skills ?? null
  if (!triggers || !inventory) return ''
  const inv = inventory
  const usable = triggers.skills.filter(s => {
    const slash = slashFor(s, inv)
    return slash && !isExplicit(text, s, slash)
  })
  const hit = findSkill(text, usable, shown)
  const slash = hit && slashFor(hit, inv)
  if (!hit || !slash) return ''
  shown.add(hit.name)
  return note(slash, await langOf($))
}
