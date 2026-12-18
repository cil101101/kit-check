import { expect, test } from 'claude-code/testing'

import type { InventoryRow, SkillRow } from '../types'
import { findSkill, isExplicit, note, parseLang, parseSwitch, slashFor } from './match'

const skill = (over: Partial<SkillRow>): SkillRow => ({
  name: 'x', source: 'user', enabled: true, description: '', how: '', summary_zh: '', triggers_en: [], triggers_zh: [], natural: [], weak: [], costly: false, ...over,
})
const council = skill({ name: 'llm-council', triggers_en: ['council this'], triggers_zh: ['幫我決定', '猶豫'] })
const design = skill({ name: 'impeccable', source: 'impeccable', triggers_zh: ['首頁設計'], weak: ['design', '設計', 'ui'] })
const reddit = skill({ name: 'reddit-readonly', triggers_zh: ['看 reddit'] })
const inv: InventoryRow[] = [
  { id: 'llm-council', name: 'llm-council', plugin: null, enabled: 1 },
  { id: 'impeccable:impeccable', name: 'impeccable', plugin: 'impeccable@impeccable', enabled: 1 },
  { id: 'reddit', name: 'reddit-readonly', plugin: null, enabled: 1 },
  { id: 'old', name: 'old', plugin: null, enabled: 0 },
]

test('one best match only, and a generic word alone does not fire', () => {
  expect(findSkill('我很猶豫要不要換工作，幫我決定', [council, design], new Set())?.name).toBe('llm-council')
  expect(findSkill('幫我改一下設計', [council, design], new Set())).toBe(undefined)
  expect(findSkill('首頁設計怎麼改', [council, design], new Set())?.name).toBe('impeccable')
})

test('a skill already reminded this session is not reminded again', () => {
  expect(findSkill('幫我決定', [council], new Set(['llm-council']))).toBe(undefined)
})

test('the command uses the folder name and the plugin prefix from the inventory', () => {
  expect(slashFor(reddit, inv)).toBe('/reddit')
  expect(slashFor(design, inv)).toBe('/impeccable:impeccable')
  expect(slashFor(skill({ name: 'old' }), inv)).toBe(undefined) // disabled: no reminder
  expect(slashFor(skill({ name: 'gone' }), inv)).toBe(undefined) // not installed any more
})

test('naming the skill yourself is a request, not a reminder case', () => {
  expect(isExplicit('用 /reddit 看一下', reddit, '/reddit')).toBe(true)
  expect(isExplicit('council this please', council, '/llm-council')).toBe(true)
  expect(isExplicit('幫我決定', council, '/llm-council')).toBe(false)
})

test('switching reminders by talking, without catching ordinary requests', () => {
  expect(parseSwitch('關掉技能提醒')).toBe('off')
  expect(parseSwitch('不要提醒了')).toBe('off')
  expect(parseSwitch('打開技能提醒')).toBe('on')
  expect(parseSwitch('幫我把網站的到期提醒關掉，然後寄信給客戶確認續約')).toBe(null)
})

test('the note asks for exactly one short line', () => {
  expect(note('/reddit', 'zh')).toContain('「💡 可用 /reddit」這一行')
  expect(note('/reddit')).toContain('"💡 Try /reddit"') // English unless chosen otherwise
})

test('english note and switches', () => {
  expect(note('/reddit', 'en')).toContain('"💡 Try /reddit"')
  expect(parseSwitch('turn off skill reminders')).toBe('off')
})

test('switching language by talking, only about this tool', () => {
  expect(parseLang('技能提醒改英文')).toBe('en')
  expect(parseLang('skill reminders in English please')).toBe('en')
  expect(parseLang('報告換成中文')).toBe('zh')
  expect(parseLang('幫我把這封信改成英文')).toBe(null)
})
