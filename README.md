# kit-check

A Claude Code plugin that checks the kit every session carries: your skills, plugins, agents and MCP tools. It shows what each one costs in tokens, which you never use, and which are duplicates. It turns off the ones you pick and can undo every change.

Every enabled skill, plugin agent and loaded tool puts its description into each new session. With a few hundred of them that adds up fast, mostly for things you have never used.

Formerly called skill-manager. The old `/myskills` command still works, and your data moves to the new folder on its own.

## What it does

- **`/kitcheck`** prints a cleanup report: how many skills are enabled, how many tokens their listing takes in every session and how many don't fit in it at all (Claude's own count), which ones have no recorded use, which ones are identical, and which you use most. A plugins section shows, for each plugin, the tokens it adds to every session (skills, agents and MCP tools together) and how often its skills were used, so you can see which whole plugins are worth keeping. Reports and reminders are in English by default; `/kitcheck zh` switches to 繁體中文 and `/kitcheck en` switches back. You can also just say "skill reminders in Chinese" or 「技能提醒改中文」. The choice is remembered.
- **Disable and restore.** Ask Claude to disable skills from the report. Your own skills and commands are moved to a disabled folder; nothing is deleted. Plugin skills can only be turned off with their whole plugin, through `claude plugin disable`. Every action is logged, and `restore` undoes it.
- **Usage history that lasts.** Claude Code deletes transcripts after 30 days by default. At each session start the plugin reads only new transcript lines and records which skill was used and when. That history stays after the transcripts are gone.
- **One-line reminders, no setup.** When a message clearly matches one of your installed skills, the reply starts with one line such as `💡 Try /site-report`. The keywords come from each skill's own description, rebuilt at every session start, so they fit whatever you have installed. At most one per message and three per session. Say "turn off skill reminders" to stop them. For finer control, write your own `triggers.json` (below); it replaces the automatic keywords.

## Requirements

- Claude Code with the `claude` command on your PATH
- Python 3.10 or newer on your PATH as `python` or `python3` (standard library only, nothing to install)
- Tested on Windows. macOS and Linux should work but have not been tested yet: please open an issue if something breaks.

## Privacy

The plugin reads your Claude Code transcripts (`~/.claude/projects/`) **on your own machine**. It stores only the skill name, the time and the session id of each use. It never stores your messages, and it sends nothing anywhere.

## Safety

Disabling never deletes anything: your own skills are moved to a disabled folder and plugins are turned off with Claude Code's own command. Every action is logged and `restore last` undoes it. You use it at your own risk (see the license); back up `~/.claude` first if you are unsure.

## Install

At the prompt of a Claude Code terminal session:

```
/plugin install kit-check --marketplace cil101101/kit-check
```

Answer `y` to add the marketplace, then choose a scope (user is the usual one).

From a shell:

```sh
claude plugin install kit-check --marketplace cil101101/kit-check
```

In the desktop app: click + next to the prompt box, then Plugins, Add marketplace with `cil101101/kit-check`, then Add plugin.

Then type `/kitcheck`.

## Your data

Your data lives in `~/.claude/kit-check/`, outside the plugin folder, so updating the plugin never touches it.

| File | What it is |
|---|---|
| `skills.db` | SQLite database: skills, recorded uses, the action log |
| `summary.json` | the report data, exported for the plugin |
| `config.json` | optional settings (below) |
| `triggers.auto.json` | reminder keywords built from your skills' descriptions (rebuilt each scan) |
| `triggers.json` | optional hand-made reminder keywords; when present, used instead of the automatic ones |

`config.json`, every key optional:

```json
{
  "disabled_dirs": ["~/.claude/skills_disabled"],
  "self_made": ["my-*"],
  "origins": { "some-skill": "github:owner/repo" }
}
```

The first `disabled_dirs` entry is where disabled skills are moved. It defaults to `~/.claude/skills_disabled`.

## Command line

```sh
python scripts/kitcheck.py scan | report | history | where | selftest
python scripts/kitcheck.py disable <skill or command> ...
python scripts/kitcheck.py disable-plugin <plugin> ...
python scripts/kitcheck.py restore [batch|last]
```

Add `--lang zh` for messages in 繁體中文.

## Limits

- "No recorded use" is not the same as "never used". A skill that Claude follows without calling it, for example by reading its file directly, is not recorded.
- On the first scan, history only goes back as far as your transcripts do, usually 30 days.
- Token numbers are estimates: description length divided by 3.5.
- Skills synced from claude.ai and plugins that policy enables are listed, but this plugin can't turn them off.

## License

MIT. Made by [CIL Digital Service](https://cil101101.com).
