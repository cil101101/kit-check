import type { InventoryRow, SkillRow } from '../types'

// matching carried over from the plugin-hint mod (31 tests there); only the note is new: one short line
const CJK = /[㐀-鿿]/

export function normalize(s: string): string {
  return s
    .normalize('NFKC')
    .replace(/[‘’ʼ]/g, "'")
    .toLowerCase()
    .replace(/[^a-z0-9'㐀-鿿]+/g, ' ')
    .trim()
}

const escapeRe = (s: string): string => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

// ASCII phrases match as whole words ("ui" is not found inside "build"); anything with CJK matches anywhere
function phraseMatches(text: string, phrase: string): boolean {
  const p = normalize(phrase)
  if (!p) return false
  if (CJK.test(p)) return text.includes(p)
  return new RegExp(`(?<![a-z0-9])${escapeRe(p)}(?![a-z0-9])`).test(text)
}

export function findSkill(raw: string, skills: SkillRow[], shown: Set<string>): SkillRow | undefined {
  const text = normalize(raw)
  if (!text) return undefined
  let best: { s: SkillRow; score: number } | undefined
  for (const s of skills) {
    if (shown.has(s.name)) continue
    const strong = [...s.triggers_en, ...s.triggers_zh, ...s.natural].filter(t => phraseMatches(text, t)).length
    const weak = new Set(s.weak.map(normalize).filter(w => phraseMatches(text, w))).size
    // a generic word alone is not enough: it needs a strong trigger or a second, different generic word
    if (strong < 1 && weak < 2) continue
    const score = strong * 2 + weak
    if (!best || score > best.score) best = { s, score }
  }
  return best?.s
}

// the person already named the skill or its own trigger: that is a request, not something to remind about
export function isExplicit(raw: string, skill: SkillRow, slash: string): boolean {
  const text = normalize(raw)
  return phraseMatches(text, skill.name) || phraseMatches(text, slash) || skill.triggers_en.some(t => phraseMatches(text, t))
}

// "關掉技能提醒" / "打開提醒": only short messages or ones that say 技能提醒, so ordinary requests never flip it
export function parseSwitch(raw: string): 'on' | 'off' | null {
  const t = raw.trim().toLowerCase()
  if (!/技能(提醒|提示)|skill reminders?/.test(t) && t.length > 12) return null
  if (/(關掉|關閉|停止|不要|別再?|停掉).{0,4}(提醒|提示)|turn off skill reminders?|skill reminders? off/.test(t)) return 'off'
  if (/(打開|開啟|恢復|重新開啟?|開回).{0,4}(提醒|提示)|turn on skill reminders?|skill reminders? on/.test(t)) return 'on'
  return null
}

// the command to type for a skill, or undefined when the skill is not enabled any more
export function slashFor(row: SkillRow, inventory: InventoryRow[]): string | undefined {
  const plugin = row.source === 'user' ? null : row.source.split('@')[0]
  const hit = inventory.find(
    i => i.enabled && (plugin ? (i.plugin ?? '').split('@')[0] === plugin : !i.plugin) && (i.name === row.name || i.id.split(':').pop() === row.name),
  )
  return hit && `/${hit.id}`
}

export type Lang = 'zh' | 'en'

// "技能提醒改英文" / "skill reminders in English": short messages about this tool only
export function parseLang(raw: string): Lang | null {
  const t = raw.trim().toLowerCase()
  if (t.length > 40 || !/技能|提醒|報告|skill|reminder|myskills|kitcheck/.test(t)) return null
  if (/(改|換|切換|設|用|變)成?\s*英文|in english|to english/.test(t)) return 'en'
  if (/(改|換|切換|設|用|變)成?\s*中文|in chinese|to chinese/.test(t)) return 'zh'
  return null
}

export const note = (slash: string, lang: Lang = 'en'): string =>
  lang === 'en'
    ? `\n\n[kit-check reminder, not written by the user: make the first line of your reply exactly "💡 Try ${slash}" and nothing else; do not start the skill yourself; then answer normally.]`
    : `\n\n[kit-check 提醒，非用戶所寫：請在回覆的第一行只寫「💡 可用 ${slash}」這一行，不加說明、不要自行啟動，然後正常回答。]`
