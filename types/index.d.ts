export type SkillRow = {
  name: string
  source: string // 'user' or the plugin it belongs to
  enabled: boolean
  description: string
  how: string
  summary_zh: string
  triggers_en: string[]
  triggers_zh: string[]
  natural: string[]
  weak: string[]
  costly: boolean
}

export type SkillData = { built: string; skills: SkillRow[] }

// one row of summary.json written by skillmgr.py
export type InventoryRow = { id: string; name: string; plugin: string | null; enabled: number }
