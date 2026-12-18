"""kit-check: see what every Claude Code session carries (skills, plugins, agents, MCP tools) and clean it up.

python kitcheck.py scan     # rebuild the skill list, add new usage from transcripts
python kitcheck.py report   # print the cleanup report
python kitcheck.py disable <skill or command> ...      # move your own skills out; logged, nothing deleted
python kitcheck.py disable-plugin <plugin> ...          # turn whole plugins off via `claude plugin disable`
python kitcheck.py restore [batch|last]                 # undo
python kitcheck.py history
python kitcheck.py where                                # print the data folder
python kitcheck.py selftest
Standard library only. Your data lives in ~/.claude/kit-check/: skills.db (the source of truth), summary.json
(exported for the mod), config.json (optional settings), triggers.auto.json (reminder keywords from skill descriptions) and triggers.json (optional hand-made keywords that replace them).
"""
import fnmatch, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, time
from pathlib import Path

HOME = Path.home() / ".claude"
DATA = HOME / "kit-check"  # outside the plugin folder, so a plugin update never touches your data
if not DATA.exists() and (HOME / "skill-manager" / "skills.db").exists():  # this tool was called skill-manager until v0.4
    try:
        (HOME / "skill-manager").rename(DATA)
    except OSError:
        pass  # another run may hold it open; the next run tries again
LANG = "en"  # "zh" with --lang zh (the mod passes the person's choice)
CONFIG = DATA / "config.json"  # optional: {"disabled_dirs": [...], "self_made": ["my-*"], "origins": {"skill-id": "..."}}


def say(zh, en):
    return en if LANG == "en" else zh


def config():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def frontmatter(text):
    """name and description from a SKILL.md / command .md header; folded and block values included."""
    m = re.match(r"^﻿?---\s*\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    out, key, lines = {}, None, m.group(1).splitlines()
    for line in lines:
        kv = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if kv:
            key, val = kv.group(1), kv.group(2).strip()
            out[key] = "" if val in ("|", ">", ">-", "|-") else val.strip("'\"")
        elif key and line.startswith((" ", "\t")):
            out[key] = (out[key] + " " + line.strip()).strip()
    return out


def body_hash(text):
    """Content fingerprint that ignores whitespace and the name line, so a renamed copy still matches."""
    text = re.sub(r"(?m)^name:.*$", "", text)
    return hashlib.sha1(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()


def real(p):
    try:
        return str(Path(os.path.realpath(p))).lower()
    except OSError:
        return str(p).lower()


def _is_junction(p):
    if hasattr(os.path, "isjunction"):  # Python 3.12+
        return os.path.isjunction(p)
    return os.path.exists(p) and os.path.realpath(p).lower() != os.path.abspath(p).lower()  # older Python: any redirect counts


def entry(sid, kind, path, origin, enabled, plugin=None):
    md = path / "SKILL.md" if kind == "skill" else path
    try:
        text = md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    fm = frontmatter(text)
    desc = fm.get("description", "")
    return dict(id=sid, kind=kind, name=fm.get("name") or sid.split(":")[-1], path=str(path), real_path=real(path),
                origin=origin, enabled=int(enabled), plugin=plugin, description=desc,
                # shortcut: chars/3.5 is a rough token estimate; use a tokenizer if exact numbers ever matter
                tokens=round((len(sid) + len(desc)) / 3.5), hash=body_hash(text))


def skill_dirs(folder):
    return sorted(p for p in Path(folder).glob("*") if (p / "SKILL.md").is_file()) if Path(folder).is_dir() else []


def origin_of(sid, path, cfg, lock):
    for pattern in cfg.get("self_made", []):
        if fnmatch.fnmatch(sid, pattern):
            return "self-made"
    if sid in cfg.get("origins", {}):
        return cfg["origins"][sid]
    if sid in lock:
        return "github:" + lock[sid].get("source", "?")
    if (Path(path) / ".git").exists():
        return "git clone"
    return "unknown"


def collect():
    cfg, rows = config(), []
    try:
        lock = json.loads((Path.home() / ".agents" / ".skill-lock.json").read_text(encoding="utf-8")).get("skills", {})
    except (OSError, ValueError):
        lock = {}
    user = HOME / "skills"
    for p in skill_dirs(user):
        rows.append(entry(p.name, "skill", p, origin_of(p.name, p, cfg, lock), True))
    for sync in (user / "synced").glob("*") if (user / "synced").is_dir() else []:
        for p in skill_dirs(sync):
            rows.append(entry("anthropic-skills:" + p.name, "skill", p, "claude.ai sync", True))
    for d in disabled_dirs():
        for p in skill_dirs(d):
            rows.append(entry(p.name, "skill", p, origin_of(p.name, p, cfg, lock), False))
    for p in sorted((HOME / "commands").glob("*.md")):
        rows.append(entry(p.stem, "command", p, origin_of(p.stem, p, cfg, lock), True))
    for d in disabled_dirs()[:1]:
        for p in sorted((Path(d) / "_commands").glob("*.md")):
            rows.append(entry(p.stem, "command", p, origin_of(p.stem, p, cfg, lock), False))
    rows += plugin_rows()
    return [r for r in rows if r]


def plugin_list():
    """Claude Code's own view of plugins (on/off and folder). Falls back to an empty list if the CLI is missing."""
    exe = shutil.which("claude")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "plugin", "list", "--json"], capture_output=True, text=True, encoding="utf-8", timeout=120)
        return json.loads(out.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


def plugin_rows():
    plugins = {}
    for p in plugin_list():
        if not p.get("installPath") or p["id"].split("@")[-1] in ("inline", "skills-dir"):  # dev mods / plain skill folders are counted elsewhere
            continue
        cur = plugins.setdefault(p["id"], dict(path=p["installPath"], enabled=False))
        cur["enabled"] |= bool(p.get("enabled"))
    known = {real(v["path"]) for v in plugins.values()}
    # plugins whose folder exists but Claude Code's list doesn't mention (e.g. enabled by a policy): newest version, status unknown
    cache = HOME / "plugins" / "cache"
    for plug in cache.glob("*/*") if cache.is_dir() else []:
        versions = sorted((v for v in plug.iterdir() if v.is_dir()), key=lambda v: v.stat().st_mtime)
        if versions and not any(real(v) in known for v in versions):
            plugins[f"{plug.name}@{plug.parent.name} (not in plugin list)"] = dict(path=str(versions[-1]), enabled=True)
    rows = []
    for key, info in plugins.items():
        base, name = Path(info["path"]), key.split("@")[0]
        for p in skill_dirs(base / "skills"):
            rows.append(entry(f"{name}:{p.name}", "skill", p, "plugin:" + key, info["enabled"], key))
        for p in sorted((base / "commands").glob("*.md")) if (base / "commands").is_dir() else []:
            rows.append(entry(f"{name}:{p.stem}", "command", p, "plugin:" + key, info["enabled"], key))
    return rows


SCHEMA = """
create table if not exists skills(id text, kind text, name text, path text primary key, real_path text, origin text,
  enabled int, plugin text, description text, tokens int, hash text, seen_at text);
create table if not exists uses(skill text, at text, session text, how text, unique(skill, at, session, how));
create table if not exists files(path text primary key, size int, offset int);
create table if not exists actions(batch text, at text, what text, target text, src text, dst text, scope text, cwd text, undone_at text);
"""

TOOL = re.compile(r'"name":"Skill","input":\{"skill":"([^"]+)"')
CMD = re.compile(r"<command-name>/?([^<\s]+)</command-name>")
TS = re.compile(r'"timestamp":"([^"]+)"')


def read_new_uses(db):
    """Append-only transcripts: read each file from where the last scan stopped, so history survives their deletion."""
    added = 0
    for dirpath, _, files in os.walk(HOME / "projects", followlinks=True):
        for f in files:
            if not f.endswith(".jsonl"):
                continue
            p = os.path.join(dirpath, f)
            size = os.path.getsize(p)
            row = db.execute("select offset from files where path=?", (p,)).fetchone()
            start = row[0] if row and row[0] <= size else 0
            if start == size:
                continue
            session = Path(p).stem
            with open(p, "rb") as fh:
                fh.seek(start)
                chunk = fh.read()
            end = chunk.rfind(b"\n") + 1  # leave a half-written last line for next time
            for line in chunk[:end].decode("utf-8", "replace").splitlines():
                ts = TS.search(line)
                if not ts:
                    continue
                hits = [(s, "model") for s in TOOL.findall(line)]
                if '"type":"user"' in line:
                    hits += [(c, "typed") for c in CMD.findall(line)]
                for skill, how in hits:
                    added += db.execute("insert or ignore into uses values(?,?,?,?)", (skill, ts.group(1), session, how)).rowcount
            db.execute("insert or replace into files values(?,?,?)", (p, size, start + end))
    return added


def scan():
    db = open_db()
    now = time.strftime("%Y-%m-%dT%H:%M:%S")
    rows = collect()
    with db:
        db.execute("delete from skills")
        db.executemany("insert or replace into skills values(:id,:kind,:name,:path,:real_path,:origin,:enabled,:plugin,"
                       ":description,:tokens,:hash,'" + now + "')", rows)
        added = read_new_uses(db)
    summary = build_summary(db)
    tmp = DATA / "summary.json.tmp"
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DATA / "summary.json")  # atomic: the mod never reads a half-written file
    tmp = DATA / "triggers.auto.json.tmp"
    tmp.write_text(json.dumps(auto_triggers(db), ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DATA / "triggers.auto.json")
    db.close()
    print(f"scanned {len(rows)} skills/commands, {added} new uses recorded")


QUOTED = re.compile(r'["“「『]([^"”」』\n\\]{3,60})["”」』]')
WORD = re.compile(r"[a-z][a-z0-9]{3,}")
STOP = set("""use used uses using when user users want wants asks asked asking also this that with from into your their
them they have been will would should could which what about such like make makes made only more most other some than then
there these those each very just same over under after before while where does doesn need needs help helps skill skills
claude code tool tools file files work works task tasks trigger triggers mandatory strong including includes says said""".split())


def auto_triggers(db):
    """Reminder keywords built from each enabled skill's own description, for anyone without a hand-made triggers.json.
    Quoted phrases ("deploy my app", 「網站設計報告」) are strong; rare description words are weak and need two to match."""
    rows = db.execute("select name, plugin, description from skills where enabled=1").fetchall()
    words = [(n, p, d or "", list(dict.fromkeys(w for w in WORD.findall((d or "").lower()) if w not in STOP))) for n, p, d in rows]
    df = {}
    for *_, ws in words:
        for w in ws:
            df[w] = df.get(w, 0) + 1
    rare = max(3, len(rows) // 100)  # a word in more than ~1% of skills says nothing about which one
    out = []
    for name, plugin, desc, ws in words:
        natural = [q.strip() for q in QUOTED.findall(desc) if len(q.strip()) >= 6 or re.search(r"[㐀-鿿]{2}", q)]
        parts = [p for p in re.split(r"[^a-z0-9]+", name.lower()) if len(p) >= 3 and p not in STOP]  # slack-gif-creator: gif counts
        weak = parts + [w for w in ws if df[w] <= rare and w not in parts][:8]
        weak = list(dict.fromkeys(weak + [w[:-1] for w in weak if w.endswith("s") and not w.endswith("ss")]))  # labels -> label too
        if natural or len(weak) >= 2:
            out.append({"name": name, "source": plugin or "user", "enabled": True, "description": "", "how": "", "summary_zh": "",
                        "triggers_en": [], "triggers_zh": [], "natural": natural, "weak": weak, "costly": False})
    return {"built": time.strftime("%Y-%m-%d"), "auto": True, "skills": out}


def build_summary(db):
    cur = db.execute("select * from skills")
    cols = [c[0] for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur]
    first = db.execute("select min(at) from uses").fetchone()[0]
    uses = {}
    for skill, at, n in db.execute("select lower(skill), max(at), count(*) from uses group by lower(skill)"):
        uses[skill] = (at, n)
    by_real = {}
    for r in rows:
        by_real.setdefault(r["real_path"], []).append(r)
    unique = [g[0] for g in by_real.values()]  # the same folder reached through a link counts once
    by_hash, by_id = {}, {}
    for r in unique:
        by_hash.setdefault(r["hash"], []).append(r)
        by_id.setdefault(r["id"].lower(), []).append(r)
        # a plugin skill can be typed without its prefix (/impeccable), so fall back to the short name
        hit = uses.get(r["id"].lower()) or (uses.get(r["id"].split(":")[-1].lower()) if r["plugin"] else None)
        r["last_used"], r["uses"] = hit if hit else (None, 0)
    identical = [g for g in by_hash.values() if len(g) > 1]
    # a skill and a command sharing a name inside one plugin is that plugin's own choice, not a clash
    clashes = [g for g in by_id.values() if len(g) > 1 and len({x["hash"] for x in g}) > 1 and len({x["plugin"] for x in g}) > 1]
    candidates = []
    for r in unique:
        if not r["enabled"]:
            continue
        reasons = []
        twins = [t["id"] for t in by_hash[r["hash"]] if t is not r and t["enabled"]]
        if twins:
            reasons.append("內容跟 " + "、".join(twins[:3]) + " 完全相同")
        if not r["uses"] and first:
            reasons.append(f"{first[:10]} 以來沒有使用紀錄")
        if reasons:
            candidates.append(dict(id=r["id"], kind=r["kind"], origin=r["origin"], plugin=r["plugin"], tokens=r["tokens"], reasons=reasons))
    enabled = [r for r in unique if r["enabled"]]
    return dict(
        built=time.strftime("%Y-%m-%d %H:%M"), history_from=first and first[:10],
        totals=dict(all=len(unique), enabled=len(enabled), disabled=len(unique) - len(enabled),
                    enabled_tokens=sum(r["tokens"] for r in enabled), used=sum(1 for r in enabled if r["uses"]),
                    unknown_origin=sum(1 for r in enabled if r["origin"] == "unknown")),
        identical_groups=[[label(r) for r in g] for g in identical],
        name_clashes=[[label(r) for r in g] for g in clashes],
        candidates=sorted(candidates, key=lambda c: (-len(c["reasons"]), -c["tokens"])),
        skills=[{k: r[k] for k in ("id", "name", "plugin", "kind", "origin", "enabled", "tokens", "uses", "last_used", "path")} for r in unique],
    )


def label(r):
    return f"{r['id']}（{r['origin']}，{'啟用' if r['enabled'] else '停用'}）"


def engine():
    """Claude's own count of the skill listing, saved by the mod at each /kitcheck; None from a plain command line."""
    try:
        e = json.loads((DATA / "engine.json").read_text(encoding="utf-8"))
        tok = {}
        for r in e["skills"]["rows"]:
            short = r["name"].split(":")[-1]
            tok[f"{r['plugin'].split('@')[0]}:{short}" if r["plugin"] else r["name"]] = r["tokens"]
        return e, tok
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None, {}


def plugin_report(s, e, tok):
    """One line per enabled plugin: what it adds to every session and how often its skills were used."""
    ps = {}
    new = lambda: dict(tokens=0, items=0, agents=0, mcp=0, uses=0, last=None)
    for x in s["skills"]:
        if x["plugin"] and x["enabled"]:
            p = ps.setdefault(x["plugin"].split("@")[0], new())
            p["items"] += 1
            p["tokens"] += tok.get(x["id"], x["tokens"])
            p["uses"] += x["uses"]
            p["last"] = max(filter(None, (p["last"], x["last_used"])), default=None)
    # Claude lists only loaded plugins' agents and tools, so a plugin with no skills still gets its line
    for a in (e or {}).get("agents") or []:  # agent types read "plugin:agent"
        if a.get("source") == "plugin" and ":" in a["type"]:
            p = ps.setdefault(a["type"].split(":")[0], new())
            p["agents"] += 1
            p["tokens"] += a["tokens"]
    for t in (e or {}).get("mcp") or []:  # a plugin's servers read "plugin_<plugin>_<server>" (seen 2026-12)
        srv = t["server"]
        if not srv.startswith("plugin_"):
            continue
        rest = srv[len("plugin_"):]  # plugin names hold "_" and "-", so prefer a plugin already listed
        name = next((k for k in sorted(ps, key=len, reverse=True) if rest.startswith(k + "_")), rest.rsplit("_", 1)[0])
        if name:
            p = ps.setdefault(name, new())
            p["mcp"] += 1
            p["tokens"] += t["tokens"] if t.get("loaded") else 0  # a deferred tool costs nothing until loaded
    if not ps:
        return
    print(say(f"\n外掛（{len(ps)} 個啟用中，依每次對話佔的 token 排序；外掛只能整個開關）：",
              f"\nPlugins ({len(ps)} enabled, by tokens added to every session; a plugin turns on or off as a whole):"))
    total = sum(p["tokens"] for p in ps.values()) or 1
    for name, p in sorted(ps.items(), key=lambda kv: -kv[1]["tokens"]):
        parts = say(f"{p['items']} 個技能／指令", f"{p['items']} skills/commands") + \
            (say(f"、{p['agents']} 個代理人", f", {p['agents']} agents") if p["agents"] else "") + \
            (say(f"、{p['mcp']} 個 MCP 工具", f", {p['mcp']} MCP tools") if p["mcp"] else "")
        last = (p["last"] or "?")[:10]
        use = say(f"技能用過 {p['uses']} 次，最近 {last}", f"skills used {p['uses']}x, last {last}") if p["uses"] else \
            say("技能沒有使用紀錄；代理人／MCP 用沒用看不到", "no recorded skill use; agent/MCP use can't be seen") if p["agents"] or p["mcp"] else \
            say("⚠ 沒有使用紀錄", "⚠ no recorded use")
        print(f"  {name}: {p['tokens']:,} {say('token', 'tokens')} ({p['tokens'] * 100 // total}%) · {parts} · {use}")
    print(say(f"  （% 是佔所有外掛合計 {total:,} token 的比例。使用紀錄從 {s.get('history_from') or '第一次掃描'} 起算，只算技能和指令。"
              + ("" if e and "agents" in e else "代理人和 MCP 工具的 token 要在 Claude Code 裡打一次 /kitcheck 才會算進來。") + "關掉整個外掛：disable-plugin <名稱>）",
              f"  (% is the share of {total:,} tokens for all plugins together. Use history starts {s.get('history_from') or 'at the first scan'} and counts skills and commands only. "
              + ("" if e and "agents" in e else "Agent and MCP tool tokens are added after you type /kitcheck once in Claude Code. ") + "To turn one off: disable-plugin <name>)"))


def report():
    s = json.loads((DATA / "summary.json").read_text(encoding="utf-8"))
    t = s["totals"]
    e, tok = engine()
    for c in s["candidates"]:  # Claude's figure where it lists the skill; commands keep the estimate
        c["tokens"] = tok.get(c["id"], c["tokens"])
    if e:
        k, m = e["skills"], e.get("commands")
        print(say(f"Claude 自己算的：技能清單每次對話佔 {k['tokens']:,} token，{k['total']} 個技能裡放進清單的有 {k['included']} 個。",
                  f"Claude's own count: the skill listing takes {k['tokens']:,} tokens in every session; {k['included']} of {k['total']} skills fit in it."))
        if k["included"] < k["total"]:
            print(say(f"⚠ 另外 {k['total'] - k['included']} 個超出清單上限：Claude 看不到它們的說明，不會自己想到要用。清掉用不到的，其他的才放得進去。",
                      f"⚠ The other {k['total'] - k['included']} are over the listing's limit: Claude never sees their descriptions, so it won't think of using them. Clearing unused ones makes room."))
        if m:
            print(say(f"指令清單另佔 {m['tokens']:,} token（{m['included']}/{m['total']} 個）。",
                      f"The command listing takes another {m['tokens']:,} tokens ({m['included']}/{m['total']})."))
        print(say(f"啟用中 {t['enabled']} 個技能／指令，停用 {t['disabled']} 個。資料 {s['built']}",
                  f"{t['enabled']} skills/commands enabled, {t['disabled']} disabled. Data {s['built']}"))
    else:
        print(say(f"啟用中 {t['enabled']} 個技能／指令，每次對話開頭的描述約 {t['enabled_tokens']:,} token（估計；在 Claude Code 裡打 /kitcheck 可拿到 Claude 自己算的數字）。停用 {t['disabled']} 個。資料 {s['built']}",
                  f"{t['enabled']} skills/commands enabled; their descriptions take about {t['enabled_tokens']:,} tokens at the start of every session (estimate; type /kitcheck in Claude Code for Claude's own count). {t['disabled']} disabled. Data {s['built']}"))
    print(say(f"使用紀錄從 {s['history_from'] or '（尚無）'} 開始；這段期間用過的有 {t['used']} 個。來源不明 {t['unknown_origin']} 個。",
              f"Usage history starts {s['history_from'] or '(none yet)'}; {t['used']} were used in that time. Origin unknown: {t['unknown_origin']}."))
    if s["identical_groups"]:
        print(say("\n內容完全相同：", "\nIdentical content:"))
        for g in s["identical_groups"]:
            print("  " + " = ".join(g))
    if s["name_clashes"]:
        print(say("\n同名但內容不同：", "\nSame name, different content:"))
        for g in s["name_clashes"]:
            print("  " + " / ".join(g))
    plugin_report(s, e, tok)
    groups = {}
    own = [c for c in s["candidates"] if not c["plugin"]]  # plugins are judged whole, in the section above
    for c in own:
        key = say("自己的技能資料夾", "your skills folder") if c["kind"] == "skill" else say("自己的指令", "your commands")
        groups.setdefault(key, []).append(c)
    print(say(f"\n你自己的技能／指令，建議檢查 {len(own)} 個（沒有使用紀錄或內容重複）：",
              f"\nYour own skills/commands, {len(own)} to review (no recorded use or duplicate):"))
    for key, items in sorted(groups.items(), key=lambda kv: -sum(c["tokens"] for c in kv[1])):
        print(say(f"  {key}：{len(items)} 個，約 {sum(c['tokens'] for c in items):,} token", f"  {key}: {len(items)}, about {sum(c['tokens'] for c in items):,} tokens"))
    used = sorted((x for x in s["skills"] if x["uses"]), key=lambda x: -x["uses"])[:10]
    print(say("\n最常用：", "\nMost used: ") + say("、", ", ").join(f"{x['id']} ({x['uses']})" for x in used))


def open_db():
    DATA.mkdir(exist_ok=True)
    db = sqlite3.connect(DATA / "skills.db")
    db.executescript(SCHEMA)
    return db


def parked_dir():
    return Path(disabled_dirs()[0])


def disabled_dirs():
    return config().get("disabled_dirs") or [str(HOME / "skills_disabled")]


def disable(ids):
    """Move your own skills/commands out of Claude's folders. Nothing is deleted; every move is logged for restore."""
    db, batch, done = open_db(), time.strftime("%Y%m%d-%H%M%S"), []
    real_skills = Path(os.path.realpath(HOME / "skills"))  # move the entry itself (even if it is a link), never its target
    for sid in ids:
        if sid != Path(sid).name or sid in (".", ".."):
            print(say(f"略過 {sid}：只接受技能或指令的名稱，不接受路徑。", f"Skipped {sid}: give a skill or command name, not a path."))
            continue
        if ":" in sid:
            print(say(f"略過 {sid}：外掛或 claude.ai 同步的技能不能單獨停用，請用 disable-plugin 關掉整個外掛。", f"Skipped {sid}: plugin or claude.ai synced skills can't be disabled one by one; use disable-plugin for the whole plugin."))
            continue
        src_skill, src_cmd = real_skills / sid, Path(os.path.realpath(HOME / "commands")) / (sid + ".md")
        if (src_skill / "SKILL.md").is_file():
            src, dst = src_skill, parked_dir() / sid
        elif src_cmd.is_file():
            src, dst = src_cmd, parked_dir() / "_commands" / src_cmd.name
        else:
            print(say(f"略過 {sid}：在你的技能和指令資料夾裡找不到。", f"Skipped {sid}: not found in your skills or commands folder."))
            continue
        if os.path.lexists(dst):
            print(say(f"略過 {sid}：停用區已經有同名的 {dst}，不覆蓋。", f"Skipped {sid}: {dst} already exists in the disabled folder; not overwriting."))
            continue
        if (os.path.islink(src) or _is_junction(src)) and Path(src).drive.lower() != dst.drive.lower():
            print(say(f"略過 {sid}：它是連結，停用區在另一顆磁碟，搬過去會變成複製一份，不搬。", f"Skipped {sid}: it is a link and the disabled folder is on another drive, so moving would copy it."))
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        with db:  # log first: if the move then fails the row is removed, so the log never misses a move
            cur = db.execute("insert into actions values(?,?,?,?,?,?,?,?,null)", (batch, time.strftime("%Y-%m-%dT%H:%M:%S"), "move", sid, str(src), str(dst), None, None))
        try:
            shutil.move(str(src), str(dst))  # same drive: a rename, so a link moves as a link
        except OSError as e:
            with db:
                db.execute("delete from actions where rowid=?", (cur.lastrowid,))
            print(say(f"{sid} 搬移失敗：{e}", f"{sid} could not be moved: {e}"))
            continue
        done.append(sid)
    db.close()
    finish(done, batch, say("停用", "Disabled"))


def disable_plugin(names):
    """Turn whole plugins off through Claude Code's own command, in every scope where they are on."""
    db, batch, done = open_db(), time.strftime("%Y%m%d-%H%M%S"), []
    installs = plugin_list()
    exe = shutil.which("claude")
    for name in names:
        hits = [p for p in installs if p.get("enabled") and (p["id"] == name or p["id"].split("@")[0] == name)]
        if not hits:
            print(say(f"略過 {name}：Claude Code 的外掛清單裡沒有已啟用的這個外掛（policy 或同步來的外掛這裡關不掉）。", f"Skipped {name}: no enabled plugin by that name in Claude Code's plugin list (policy or synced plugins can't be turned off here)."))
            continue
        for p in hits:
            cwd = p.get("projectPath") or str(Path.home())
            out = subprocess.run([exe, "plugin", "disable", p["id"], "--scope", p["scope"]], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
            if out.returncode:
                print(say(f"{p['id']}（{p['scope']}）關閉失敗：", f"{p['id']} ({p['scope']}) could not be turned off: ") + (out.stderr or out.stdout).strip()[:200])
                continue
            with db:
                db.execute("insert into actions values(?,?,?,?,?,?,?,?,null)", (batch, time.strftime("%Y-%m-%dT%H:%M:%S"), "plugin", p["id"], None, None, p["scope"], cwd))
            done.append(f"{p['id']}（{p['scope']}）")
    db.close()
    finish(done, batch, say("關閉", "Turned off"))


def restore(batch):
    """Undo one batch (or the latest with 'last'), newest action first."""
    db = open_db()
    if batch == "last":
        row = db.execute("select batch from actions where undone_at is null order by at desc limit 1").fetchone()
        if not row:
            db.close()
            return print(say("沒有可以復原的紀錄。", "Nothing to restore."))
        batch = row[0]
    exe, done = shutil.which("claude"), []
    for rowid, what, target, src, dst, scope, cwd in db.execute(
            "select rowid, what, target, src, dst, scope, cwd from actions where batch=? and undone_at is null order by rowid desc", (batch,)).fetchall():
        if what == "move":
            if os.path.lexists(src) or not os.path.lexists(dst):
                print(say(f"{target} 沒有搬回：{'原位置已經有東西' if os.path.lexists(src) else '停用區找不到它'}。",
                          f"{target} not moved back: {'something is already at its old place' if os.path.lexists(src) else 'it is no longer in the disabled folder'}."))
                continue
            shutil.move(dst, src)
        else:
            out = subprocess.run([exe, "plugin", "enable", target, "--scope", scope], cwd=cwd, capture_output=True, text=True, encoding="utf-8")
            if out.returncode:
                print(say(f"{target} 重新啟用失敗：", f"{target} could not be turned back on: ") + (out.stderr or out.stdout).strip()[:200])
                continue
        with db:
            db.execute("update actions set undone_at=? where rowid=?", (time.strftime("%Y-%m-%dT%H:%M:%S"), rowid))
        done.append(target)
    db.close()
    finish(done, batch, say("復原", "Restored"), undo=False)


def history():
    db = open_db()
    for batch, n, first, undone in db.execute(
            "select batch, count(*), group_concat(target, '、'), sum(undone_at is not null) from actions group by batch order by batch desc limit 20").fetchall():
        print(f"{batch}: {n} {say('項', 'items')}{say('（已復原）', ' (restored)') if undone == n else ''} {first[:150]}")
    db.close()


def finish(done, batch, verb, undo=True):
    if done:
        print(say(f"{verb} {len(done)} 項（批次 {batch}）：", f"{verb} {len(done)} (batch {batch}): ") + say("、", ", ").join(done))
        print(say("重開 Claude Code 後生效。", "Takes effect when Claude Code restarts.") + (say("要復原：", " To undo: ") + "python kitcheck.py restore " + batch if undo else ""))
        scan()
    else:
        print(say(f"沒有{verb}任何項目。", f"{verb}: nothing."))


def selftest():
    fm = frontmatter("---\nname: a\ndescription: >-\n  line one\n  line two\n---\nbody")
    assert fm == {"name": "a", "description": "line one line two"}, fm
    assert frontmatter("---\r\nname: a\r\ndescription: b\r\n---\r\nx") == {"name": "a", "description": "b"}
    assert body_hash("---\nname: x\n---\nA  b") == body_hash("---\nname: y\n---\nA b")
    assert TOOL.findall('{"name":"Skill","input":{"skill":"superpowers:brainstorming","args":"x"}}') == ["superpowers:brainstorming"]
    assert CMD.findall("<command-name>/llm-council</command-name>") == ["llm-council"]
    mem = sqlite3.connect(":memory:")
    mem.executescript(SCHEMA)
    mem.executemany("insert into skills(name, plugin, description, enabled, path) values(?,?,?,1,?)", [
        ("deploy", None, 'Deploy to Vercel. Use when the user says "deploy my app" or 「幫我上線」.', "a"),
        ("pdf", "docs@m", "Fill PDF forms and merge PDF pages.", "b"), ("bare", None, "x", "c")])
    t = {s["name"]: s for s in auto_triggers(mem)["skills"]}
    assert t["deploy"]["natural"] == ["deploy my app", "幫我上線"] and t["pdf"]["source"] == "docs@m", t
    assert {"pdf", "fill", "forms", "form", "merge", "pages", "page"} <= set(t["pdf"]["weak"]) and "bare" not in t, t
    sandbox_test()
    print("selftest ok")


def sandbox_test():
    """disable -> restore round trip in a temp folder; never touches the real ~/.claude."""
    import tempfile
    global HOME, DATA, CONFIG, plugin_list
    saved = HOME, DATA, CONFIG, plugin_list
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as t:
        t = Path(t)
        HOME, DATA, CONFIG, plugin_list = t / ".claude", t / "data", t / "config.json", lambda: []
        try:
            (HOME / "skills" / "demo").mkdir(parents=True)
            (HOME / "skills" / "demo" / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n", encoding="utf-8")
            (t / "target" / "linked").mkdir(parents=True)
            (t / "target" / "linked" / "SKILL.md").write_text("---\nname: linked\n---\n", encoding="utf-8")
            subprocess.run(["cmd", "/c", "mklink", "/J", str(HOME / "skills" / "linked"), str(t / "target" / "linked")], capture_output=True)
            (HOME / "commands").mkdir()
            (HOME / "commands" / "cmd.md").write_text("x", encoding="utf-8")
            CONFIG.write_text(json.dumps({"disabled_dirs": [str(t / "parked")]}), encoding="utf-8")
            disable(["demo", "cmd", "plug:x", "missing", "linked", "..", "../skills/demo"])
            assert _is_junction(t / "parked" / "linked") and (t / "target" / "linked" / "SKILL.md").is_file()
            assert (t / "parked" / "demo" / "SKILL.md").is_file() and not (HOME / "skills" / "demo").exists()
            assert (t / "parked" / "_commands" / "cmd.md").is_file()
            s = json.loads((DATA / "summary.json").read_text(encoding="utf-8"))
            assert {x["id"]: x["enabled"] for x in s["skills"]} == {"demo": 0, "cmd": 0, "linked": 0}, s["skills"]
            restore("last")
            assert (HOME / "skills" / "demo" / "SKILL.md").is_file() and (HOME / "commands" / "cmd.md").is_file()
            assert _is_junction(HOME / "skills" / "linked")
            restore("last")  # nothing left: must not crash or move anything
            assert engine() == (None, {})  # no figures from Claude yet: the report keeps its estimate
            (DATA / "engine.json").write_text(json.dumps({"skills": {"total": 3, "included": 2, "tokens": 90, "rows": [
                {"name": "demo", "plugin": None, "tokens": 40}, {"name": "impeccable:polish", "plugin": "impeccable@x", "tokens": 50}]}}), encoding="utf-8")
            assert engine()[1] == {"demo": 40, "impeccable:polish": 50}, engine()
            report()  # must print with Claude's figures and the over-the-limit warning, without crashing
            import contextlib, io
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                plugin_report({"skills": [
                    {"id": "kit:a", "plugin": "kit@m", "enabled": 1, "tokens": 9, "uses": 2, "last_used": "2026-12-01T00:00"},
                    {"id": "kit:b", "plugin": "kit@m", "enabled": 1, "tokens": 9, "uses": 0, "last_used": None},
                    {"id": "off:c", "plugin": "off@m", "enabled": 0, "tokens": 9, "uses": 0, "last_used": None}]},
                    {"agents": [{"type": "kit:helper", "source": "plugin", "tokens": 100}],
                     "mcp": [{"server": "plugin_kit_api", "tokens": 1000, "loaded": True}, {"server": "plugin_kit_api", "tokens": 5000, "loaded": False},
                             {"server": "plugin_solo_srv", "tokens": 70, "loaded": True}]},
                    {"kit:a": 20})
            o = out.getvalue()
            assert "kit: 1,129" in o and "1 agent" in o.replace("1 個代理人", "1 agent") and "\n  off" not in o and "solo: 70" in o and "⚠" not in o.split("solo:")[1].split("\n")[0], o  # 20+9+100+1000; deferred tool and disabled plugin left out
        finally:
            HOME, DATA, CONFIG, plugin_list = saved


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Chinese messages must not crash a cp1252 console
    argv = sys.argv[1:]
    if "--lang" in argv:
        i = argv.index("--lang")
        LANG = "zh" if argv[i + 1:i + 2] == ["zh"] else "en"
        del argv[i:i + 2]
    cmd, args = (argv[0] if argv else ""), argv[1:]
    actions = {"scan": scan, "report": report, "selftest": selftest, "history": history,
               "disable": lambda: disable(args), "disable-plugin": lambda: disable_plugin(args),
               "restore": lambda: restore(args[0] if args else "last"), "where": lambda: print(DATA)}
    actions.get(cmd, lambda: print(__doc__))()
