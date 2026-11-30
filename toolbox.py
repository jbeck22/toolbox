#!/usr/bin/env python3
"""Toolbox - a browsable catalog of everything installed in Claude on this computer:
Claude Code agents, skills, slash commands, plugins and MCP servers (plus skills the
Claude Desktop app keeps locally).

  python3 toolbox.py html            write ~/toolbox.html (one self-contained file) and open it
  python3 toolbox.py serve           run the site at http://localhost:8590, always up to date
  python3 toolbox.py push            send the inventory to a Toolbox server (Docker/Unraid)
  python3 toolbox.py server          run as the server that receives pushes (used by Docker)
  python3 toolbox.py scan            print what was found (add --out file.json to save it)

Settings: ~/.toolbox/config.json (created by install.sh, or by hand - see README).
Python 3.9+, standard library only. https://github.com/jbeck22/toolbox
"""
import argparse
import concurrent.futures
import gzip
import hashlib
import hmac
import json
import os
import platform
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "1.2.0"
HOME = Path.home()
CONF_DIR = Path(os.environ.get("TOOLBOX_HOME", HOME / ".toolbox")).expanduser()
LEGACY_CONF_DIR = HOME / ".claude-catalog"
CONF_FILE = CONF_DIR / "config.json"
STATE_FILE = CONF_DIR / "last_push.json"
AI_CACHE_FILE = CONF_DIR / "ai_cache.json"
CLAUDE_DIR = Path(os.environ.get("CLAUDE_CONFIG_DIR", HOME / ".claude")).expanduser()
CLAUDE_JSON = Path(os.environ.get("CLAUDE_CONFIG_DIR", HOME)).expanduser() / ".claude.json"
WEB_DIR = Path(os.environ.get("TOOLBOX_WEB_DIR", Path(__file__).resolve().parent / "web"))
MAX_BODY_CHARS = 80_000
DEFAULT_PORT = 8590


def _desktop_dirs():
    """Where the Claude desktop app keeps its data. On Windows the Microsoft Store
    (MSIX) build redirects AppData into its package folder, so check both."""
    system = platform.system()
    if system == "Darwin":
        return [HOME / "Library" / "Application Support" / "Claude"]
    if system == "Windows":
        roaming = Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local"))
        dirs = [roaming / "Claude"]
        pkgs = local / "Packages"
        if pkgs.is_dir():
            dirs += sorted(p / "LocalCache" / "Roaming" / "Claude" for p in pkgs.glob("*Claude*"))
        return dirs
    return [Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "Claude"]


DESKTOP_DIRS = _desktop_dirs()
DESKTOP_DIR = next((d for d in DESKTOP_DIRS if d.is_dir()), DESKTOP_DIRS[0])

DEFAULT_CONFIG = {
    "server_url": "",            # e.g. http://192.168.1.10:8590 - only needed for `push`
    "token": "",                 # must match SYNC_TOKEN on the server
    "agency_repo": "~/agency-agents",  # optional: tags agency-agents by division
    "scan_known_projects": True,  # project-level .claude/ folders Claude Code knows about
    "project_roots": [],         # extra folders whose sub-folders are projects
    "scan_desktop_app": True,
    "extra_skill_dirs": [],
    "extra_agent_dirs": [],
    "include_bodies": True,      # include full definition text (searchable, viewable)
    "ai_summaries": {"enabled": False, "model": "claude-haiku-5-5", "api_key_env": "ANTHROPIC_API_KEY",
                     "api_key": ""},
}

# Folders inside the Desktop app's data dir that hold caches or per-session
# scratch copies rather than installed skills.
DESKTOP_SKIP = {"Cache", "Code Cache", "GPUCache", "IndexedDB", "Local Storage", "Session Storage",
                "Service Worker", "blob_storage", "Crashpad", "logs", "scratch-workspaces",
                "vm_bundles", "Partitions", "DawnCache", "DawnGraphiteCache", "DawnWebGPUCache",
                "node_modules", ".git", "WebStorage", "Shared Dictionary", "sentry"}

WARNINGS = []

# Older installs kept settings in ~/.claude-catalog; use them if that's all there is.
if not CONF_DIR.exists() and (LEGACY_CONF_DIR / "config.json").exists() and "TOOLBOX_HOME" not in os.environ:
    CONF_DIR = LEGACY_CONF_DIR
    CONF_FILE = CONF_DIR / "config.json"
    STATE_FILE = CONF_DIR / "last_push.json"
    AI_CACHE_FILE = CONF_DIR / "ai_cache.json"


# --------------------------------------------------------------------------- helpers
def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONF_FILE.exists():
        try:
            user = json.loads(CONF_FILE.read_text())
            for k, v in user.items():
                if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                    cfg[k].update(v)
                else:
                    cfg[k] = v
        except Exception as exc:
            sys.exit(f"Could not read {CONF_FILE}: {exc}")
    return cfg


def expand(p):
    return Path(os.path.expanduser(str(p)))


def read_text(path):
    try:
        return path.read_text(encoding="utf-8-sig", errors="replace")
    except Exception as exc:
        WARNINGS.append(f"unreadable: {path} ({exc})")
        return None


def parse_frontmatter(text):
    """Tiny YAML-subset parser: top-level `key: value`, block scalars and lists."""
    meta, body = {}, text
    if not text.startswith("---"):
        return meta, body
    m = re.match(r"^---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|$)", text, re.S)
    if not m:
        return meta, body
    body = text[m.end():]
    lines = m.group(1).splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        km = re.match(r"^([A-Za-z0-9_\-]+):\s*(.*)$", line)
        if not km:
            i += 1
            continue
        key, val = km.group(1).lower(), km.group(2).strip()
        if val in ("|", ">", "|-", ">-", "|+", ">+"):
            buf = []
            i += 1
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                buf.append(lines[i].strip())
                i += 1
            joiner = "\n" if val.startswith("|") else " "
            meta[key] = joiner.join(buf).strip()
            continue
        if val == "":
            items = []
            i += 1
            while i < len(lines) and re.match(r"^\s+-\s+", lines[i]):
                items.append(re.sub(r"^\s+-\s+", "", lines[i]).strip().strip("'\""))
                i += 1
            meta[key] = items if items else ""
            continue
        if val.startswith("[") and val.endswith("]"):
            meta[key] = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
        else:
            if (val[:1] == val[-1:]) and val[:1] in ("'", '"') and len(val) > 1:
                val = val[1:-1]
            meta[key] = val
        i += 1
    return meta, body


def as_list(v):
    if not v:
        return []
    if isinstance(v, list):
        return v
    return [x.strip() for x in str(v).split(",") if x.strip()]


def first_sentence(text, limit=220):
    text = re.sub(r"\s+", " ", text or "").strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[: limit - 1].rsplit(" ", 1)[0] + "…"


def headings(body):
    return [re.sub(r"[#*`]", "", h).strip() for h in re.findall(r"^#{2,3}\s+(.+)$", body, re.M)][:40]


HIGHLIGHT_SECTIONS = re.compile(
    r"(core mission|mission|what (it|you) do|capabilit|responsibilit|when to use|use cases|expertise|"
    r"specialt|overview|purpose|features)", re.I)


def highlights(body, limit=6):
    """Pull useful bullets, preferring a 'mission'/'capabilities' section (incl. its subsections)."""
    body = re.sub(r"```.*?```", "", body, flags=re.S)  # ignore templates/code examples
    parts = re.split(r"^(#{2,4})\s+(.+)$", body, flags=re.M)
    sections, parent_match = [], False
    for idx in range(1, len(parts), 3):
        level, title = len(parts[idx]), parts[idx + 1]
        content = parts[idx + 2] if idx + 2 < len(parts) else ""
        match = bool(HIGHLIGHT_SECTIONS.search(title))
        if level == 2:
            parent_match = match
        sections.append((0 if (match or parent_match) else 1, len(sections), content))
    sections.sort()
    picked = []
    for prio, _, content in sections:
        for b in re.findall(r"^\s*[-*]\s+(.+)$", content, re.M):
            b = re.sub(r"\*\*(.+?)\*\*", r"\1", b).strip()
            b = b.replace("`", "")
            if re.search(r"\[[^\]]*[/|][^\]]*\]|\[[A-Z][^\]]*\]|\{\{", b) or b.endswith(":"):
                continue  # template placeholder, not a real capability
            if 12 <= len(b) <= 240 and b not in picked:
                picked.append(b)
            if len(picked) >= limit:
                return picked
        if prio == 0 and len(picked) >= 4:
            return picked
    return picked


def quoted_triggers(desc):
    qs = re.findall(r"[\"“]([^\"”]{4,80})[\"”]", desc or "")
    return [q for q in qs if len(q) >= 10 and " " in q.strip()][:6]


def focus_terms(desc):
    """From 'Expert X specializing in A, B, and C' style text, return [A, B, C]."""
    d = re.sub(r"\s+", " ", desc or "")
    m = re.search(r"(?:speciali[sz]ing in|specializes in|focused on|expert in|for|covering)\s+(.+?)(?:\.|$)", d, re.I)
    chunk = m.group(1) if m else ""
    parts = [p.strip(" .") for p in re.split(r",\s*|\s+and\s+", chunk) if p.strip()]
    return [p for p in parts if 2 < len(p) < 60][:3]


def example_for(item):
    t, name, desc = item["type"], item["name"], item.get("description", "")
    if t == "agent":
        focus = focus_terms(desc)
        disp = item.get("display_name") or name
        if focus:
            ask = f"Use the {disp} agent to review this project, focusing on {', '.join(focus[:-1]) + (' and ' if len(focus) > 1 else '') + focus[-1]}. Give me a prioritized list of findings and recommended next steps."
        else:
            ask = f"Use the {disp} agent to help with this: {first_sentence(desc, 140).rstrip('.')}."
        return {"prompt": ask,
                "how": "Open Claude Code in your project folder and type this. Naming the agent makes Claude Code hand the task to it; describing a matching task also works."}
    if t == "skill":
        trig = quoted_triggers(desc)
        slash = "/" + name
        prompt = trig[0][0].upper() + trig[0][1:] if trig else first_sentence(desc, 140)
        how = (f"Type {slash} in Claude Code, or just ask in plain words - the skill loads automatically "
               f"when your request matches its description.")
        if item.get("source_kind") == "desktop":
            how = "Ask in Claude (desktop or claude.ai) in plain words - the skill loads automatically when the request matches."
            slash = None
        return {"prompt": prompt, "slash": slash, "how": how}
    if t == "command":
        hint = item.get("argument_hint", "")
        return {"prompt": f"/{name} {hint}".strip(),
                "how": "Type the slash command in Claude Code. Anything after the command name is passed in as arguments."}
    if t == "mcp":
        return {"prompt": f"Using the {name} tools, {item.get('example_task') or 'show me what you can do with this connection'}.",
                "how": "MCP tools are available automatically in apps where this server is configured. Mention the server or the task and Claude will call its tools."}
    if t == "plugin":
        return {"slash": "/plugin", "prompt": "",
                "how": "A plugin is a bundle - you use the agents, skills and commands it includes (listed below). Type /plugin in Claude Code to enable, disable or update it."}
    return {"prompt": "", "how": ""}


def content_hash(*parts):
    h = hashlib.sha256()
    for p in parts:
        h.update((p or "").encode("utf-8", "replace"))
        h.update(b"\0")
    return h.hexdigest()[:16]


def make_item(type_, name, path, text, scope, source_kind, extra=None):
    meta, body = parse_frontmatter(text)
    nm = str(meta.get("name") or name).strip()
    desc = meta.get("description") or ""
    if isinstance(desc, list):
        desc = " ".join(desc)
    if not desc:
        para = re.search(r"^(?!#)(?!\s*[-*>|])(.{40,}?)$", body, re.M)
        desc = para.group(1).strip() if para else ""
    item = {
        "type": type_,
        "name": nm,
        "slug": name,
        "display_name": nm,
        "description": desc.strip(),
        "emoji": meta.get("emoji", ""),
        "color": meta.get("color", ""),
        "vibe": meta.get("vibe", ""),
        "model": meta.get("model", ""),
        "tools": as_list(meta.get("tools") or meta.get("allowed-tools")),
        "argument_hint": ("[" + ", ".join(meta["argument-hint"]) + "]") if isinstance(meta.get("argument-hint"), list) else meta.get("argument-hint", ""),
        "scope": scope,
        "source_kind": source_kind,
        "path": str(path).replace(str(HOME), "~", 1),
        "mtime": int(path.stat().st_mtime) if path.exists() else 0,
        "headings": headings(body),
        "highlights": highlights(body),
        "body": body[:MAX_BODY_CHARS],
        "body_truncated": len(body) > MAX_BODY_CHARS,
        "hash": content_hash(text),
    }
    if extra:
        item.update(extra)
    item["id"] = f"{type_}:{scope}:{item['slug']}"
    item["summary"] = item["description"]
    item["example"] = example_for(item)
    return item


# --------------------------------------------------------------------------- scanners
def scan_agents(root, scope, kind, division_map=None, extra=None):
    out = []
    if not root.is_dir():
        return out
    for f in sorted(root.rglob("*.md")):
        if f.name.lower() in ("readme.md", "claude.md"):
            continue
        text = read_text(f)
        if text is None or not text.startswith("---"):
            continue
        slug = f.relative_to(root).with_suffix("").as_posix()
        ex = dict(extra or {})
        if division_map and f.stem in division_map:
            ex["division"] = division_map[f.stem]
        out.append(make_item("agent", slug, f, text, scope, kind, ex))
    return out


def scan_skills(root, scope, kind, extra=None, prefix=""):
    out = []
    if not root.is_dir():
        return out
    for f in sorted(root.glob("*/SKILL.md")) + sorted(root.glob("*/skill.md")):
        text = read_text(f)
        if text is None:
            continue
        slug = prefix + f.parent.name
        it = make_item("skill", slug, f, text, scope, kind, extra)
        if prefix and not it["name"].startswith(prefix):
            it["name"] = prefix + it["name"]
            it["example"] = example_for(it)
        files = [p.name for p in f.parent.iterdir() if p.name != f.name][:30]
        it["bundled_files"] = files
        out.append(it)
    return out


def scan_commands(root, scope, kind, extra=None, prefix=""):
    out = []
    if not root.is_dir():
        return out
    for f in sorted(root.rglob("*.md")):
        text = read_text(f)
        if text is None:
            continue
        rel = f.relative_to(root).with_suffix("").as_posix().replace("/", ":")
        it = make_item("command", prefix + rel, f, text, scope, kind, extra)
        it["name"] = prefix + rel  # commands are invoked by file name, not frontmatter
        it["display_name"] = "/" + it["name"]
        it["example"] = example_for(it)
        out.append(it)
    return out


def agency_division_map(repo):
    repo = expand(repo)
    mapping = {}
    labels = {}
    dj = repo / "divisions.json"
    if dj.exists():
        try:
            labels = json.loads(dj.read_text()).get("divisions", {})
        except Exception:
            pass
    if not repo.is_dir():
        return mapping, labels
    for div in labels or [d.name for d in repo.iterdir() if d.is_dir()]:
        d = repo / div
        if d.is_dir():
            for f in d.rglob("*.md"):
                mapping[f.stem] = div
    return mapping, labels


def installed_plugins():
    """Return [(plugin_name, marketplace, install_path, version, enabled)]."""
    res = []
    ip = CLAUDE_DIR / "plugins" / "installed_plugins.json"
    enabled = {}
    settings = CLAUDE_DIR / "settings.json"
    if settings.exists():
        try:
            enabled = json.loads(settings.read_text()).get("enabledPlugins", {}) or {}
        except Exception:
            pass
    if ip.exists():
        try:
            data = json.loads(ip.read_text())
            plugins = data.get("plugins", data)
            for key, entry in plugins.items():
                entries = entry if isinstance(entry, list) else [entry]
                for e in entries:
                    if not isinstance(e, dict) or not e.get("installPath"):
                        continue
                    name, _, mkt = key.partition("@")
                    res.append((name, mkt, Path(e["installPath"]), e.get("version", ""),
                                enabled.get(key, True) is not False))
                    break
        except Exception as exc:
            WARNINGS.append(f"could not parse installed_plugins.json: {exc}")
    return res


def scan_plugins():
    out = []
    for name, mkt, path, version, enabled in installed_plugins():
        if not path.is_dir():
            continue
        scope = f"Plugin: {name}"
        extra = {"plugin": name, "marketplace": mkt, "enabled": enabled}
        manifest = {}
        for mf in (path / ".claude-plugin" / "plugin.json", path / "plugin.json"):
            if mf.exists():
                try:
                    manifest = json.loads(mf.read_text())
                except Exception:
                    pass
                break
        agents = scan_agents(path / "agents", scope, "plugin", extra=extra)
        skills = scan_skills(path / "skills", scope, "plugin", extra=extra, prefix=f"{name}:")
        cmds = scan_commands(path / "commands", scope, "plugin", extra=extra, prefix=f"{name}:")
        mcp = []
        mj = path / ".mcp.json"
        if mj.exists():
            try:
                mcp = list((json.loads(mj.read_text()).get("mcpServers") or {}).keys())
            except Exception:
                pass
        desc = manifest.get("description", "")
        text = f"---\nname: {name}\ndescription: {desc}\n---\n"
        body_lines = [f"# {name}", "", desc, "", f"Marketplace: {mkt or 'local'}  ", f"Version: {version or manifest.get('version', '?')}", ""]
        for label, group in (("Agents", agents), ("Skills", skills), ("Commands", cmds)):
            if group:
                body_lines.append(f"## {label}")
                body_lines += [f"- **{g['display_name']}** - {first_sentence(g['description'], 160)}" for g in group]
                body_lines.append("")
        if mcp:
            body_lines += ["## MCP servers"] + [f"- {m}" for m in mcp] + [""]
        readme = path / "README.md"
        if readme.exists():
            body_lines += ["## README", "", (read_text(readme) or "")[:20000]]
        pmeta = {"plugin": name, "marketplace": mkt, "enabled": enabled, "version": version,
                 "contains": {"agents": len(agents), "skills": len(skills), "commands": len(cmds), "mcp": len(mcp)}}
        pit = make_item("plugin", name, path, text + "\n".join(body_lines), "Plugins", "plugin", pmeta)
        def n(c, w):
            return f"{c} {w}" + ("" if c == 1 else "s")
        pit["highlights"] = [", ".join([n(len(agents), "agent"), n(len(skills), "skill"), n(len(cmds), "command")]
                                       + ([n(len(mcp), "MCP server")] if mcp else []))]
        out += [pit] + agents + skills + cmds
    return out


SECRET_RE = re.compile(r"(?i)(key|token|secret|passw|bearer|auth)")


def redact_args(args):
    clean, hide_next = [], False
    for a in args or []:
        a = str(a)
        if hide_next:
            clean.append("••••")
            hide_next = False
            continue
        if a.startswith("-") and SECRET_RE.search(a) or a.lower() in ("--header", "-h"):
            clean.append(a)
            hide_next = True
            continue
        if SECRET_RE.search(a) and ("=" in a or ":" in a):
            clean.append(a.split("=", 1)[0].split(":", 1)[0] + "=••••")
        elif re.fullmatch(r"[A-Za-z0-9_\-\.]{32,}", a):
            clean.append("••••")
        else:
            clean.append(re.sub(r"\?.*$", "", a))
    return clean


def mcp_item(name, cfg, scope, app):
    cmd = cfg.get("command", "")
    url = re.sub(r"\?.*$", "", cfg.get("url", "") or "")
    transport = cfg.get("type") or ("http" if url else "stdio")
    args = redact_args(cfg.get("args", []))
    pkg = next((a for a in args if a.startswith("@") or ("/" not in a and not a.startswith("-") and a not in ("npx", "uvx", "-y"))), "")
    lines = [f"# {name}", "", f"**App:** {app}  ", f"**Transport:** {transport}  "]
    if url:
        lines.append(f"**URL:** `{url}`  ")
    if cmd:
        lines.append(f"**Command:** `{' '.join([os.path.basename(cmd)] + args)}`  ")
    if cfg.get("env"):
        lines.append(f"**Environment variables set:** {', '.join(sorted(cfg['env'].keys()))} (values hidden)")
    desc = f"MCP server configured in {app}" + (f" ({pkg})" if pkg else (f" at {url}" if url else "")) + "."
    text = f"---\nname: {name}\ndescription: {desc}\n---\n" + "\n".join(lines)
    it = {
        "type": "mcp", "name": name, "slug": name, "display_name": name, "description": desc,
        "emoji": "", "color": "", "vibe": "", "model": "", "tools": [], "argument_hint": "",
        "scope": scope, "source_kind": "mcp", "app": app, "transport": transport,
        "path": "~/.claude.json" if app == "Claude Code" else "~/Library/Application Support/Claude/claude_desktop_config.json", "mtime": 0, "headings": [], "highlights": [f"Transport: {transport}"]
        + ([f"Package: {pkg}"] if pkg else []) + ([f"Endpoint: {url}"] if url else []),
        "body": text.split("---\n", 2)[-1], "body_truncated": False, "hash": content_hash(text),
    }
    it["id"] = f"mcp:{app}:{name}"
    it["summary"] = desc
    it["example"] = example_for(it)
    return it


def scan_mcp():
    out = []
    cj = CLAUDE_JSON
    if cj.exists():
        try:
            data = json.loads(cj.read_text(encoding="utf-8-sig"))
            for n, c in (data.get("mcpServers") or {}).items():
                out.append(mcp_item(n, c, "MCP: Claude Code", "Claude Code"))
        except Exception as exc:
            WARNINGS.append(f"could not parse ~/.claude.json: {exc}")
    for ddir in DESKTOP_DIRS:
        dc = ddir / "claude_desktop_config.json"
        if not dc.exists():
            continue
        try:
            data = json.loads(dc.read_text(encoding="utf-8-sig"))
            for n, c in (data.get("mcpServers") or {}).items():
                out.append(mcp_item(n, c, "MCP: Claude Desktop", "Claude Desktop"))
        except Exception as exc:
            WARNINGS.append(f"could not parse {dc}: {exc}")
    return out


def scan_desktop_skills(max_seconds=20):
    """Skills the Claude Desktop app has synced locally (account/org skills)."""
    out, seen = [], set()
    for ddir in DESKTOP_DIRS:
        if ddir.is_dir():
            out += _scan_desktop_dir(ddir, seen, max_seconds)
    return out


def _scan_desktop_dir(root, seen, max_seconds):
    out = []
    start = time.time()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in DESKTOP_SKIP and not d.startswith(".")]
        if time.time() - start > max_seconds:
            WARNINGS.append("Desktop skill scan stopped early (took too long)")
            break
        if dirpath.count(os.sep) - str(root).count(os.sep) > 9:
            dirnames[:] = []
            continue
        if "SKILL.md" in filenames:
            f = Path(dirpath) / "SKILL.md"
            text = read_text(f)
            if not text:
                continue
            meta, _ = parse_frontmatter(text)
            key = (str(meta.get("name") or f.parent.name), content_hash(text))
            if key in seen:
                continue
            seen.add(key)
            it = make_item("skill", f.parent.name, f, text, "Claude Desktop", "desktop")
            it["id"] = f"skill:Claude Desktop:{it['name']}"
            out.append(it)
            dirnames[:] = []
    return out


def known_projects():
    """Project folders Claude Code has been opened in (from ~/.claude.json)."""
    try:
        data = json.loads(CLAUDE_JSON.read_text())
    except Exception:
        return []
    out = []
    for p in (data.get("projects") or {}):
        path = Path(p)
        if path.is_dir() and path != HOME:
            out.append(path)
    return out


def scan_all(cfg):
    items = []
    div_map, div_labels = agency_division_map(cfg.get("agency_repo", ""))
    items += scan_agents(CLAUDE_DIR / "agents", "Claude Code (user)", "user", div_map)
    items += scan_skills(CLAUDE_DIR / "skills", "Claude Code (user)", "user")
    items += scan_commands(CLAUDE_DIR / "commands", "Claude Code (user)", "user")
    for d in cfg.get("extra_agent_dirs", []):
        items += scan_agents(expand(d), f"Extra: {expand(d).name}", "extra", div_map)
    for d in cfg.get("extra_skill_dirs", []):
        items += scan_skills(expand(d), f"Extra: {expand(d).name}", "extra")
    items += scan_plugins()
    projects = known_projects() if cfg.get("scan_known_projects", True) else []
    for root in cfg.get("project_roots", []):
        r = expand(root)
        if r.is_dir():
            projects += [p for p in r.iterdir() if p.is_dir()]
    seen_proj = set()
    for proj in sorted(projects, key=lambda p: p.name.lower()):
        cd = proj / ".claude"
        if proj.resolve() in seen_proj or not cd.is_dir() or cd.resolve() == CLAUDE_DIR.resolve():
            continue
        seen_proj.add(proj.resolve())
        scope = f"Project: {proj.name}"
        items += scan_agents(cd / "agents", scope, "project", div_map)
        items += scan_skills(cd / "skills", scope, "project")
        items += scan_commands(cd / "commands", scope, "project")
    if cfg.get("scan_desktop_app", True):
        items += scan_desktop_skills()
    items += scan_mcp()
    seen, uniq = set(), []
    for it in items:
        if it["id"] in seen:
            continue
        seen.add(it["id"])
        if not cfg.get("include_bodies", True):
            it["body"], it["headings"] = "", []
        uniq.append(it)
    return uniq, div_labels


def build_payload(cfg):
    del WARNINGS[:]
    items, div_labels = scan_all(cfg)
    if cfg.get("ai_summaries", {}).get("enabled"):
        ai_enrich(items, cfg["ai_summaries"])
    return {"generated_at": time.time(), "host": socket.gethostname(), "items": items,
            "divisions": div_labels, "warnings": list(WARNINGS), "toolbox_version": VERSION}


def locations_report():
    """Plain list of the places scanned, for when nothing turns up."""
    rows = [("Claude Code folder", CLAUDE_DIR), ("Claude Code settings", CLAUDE_JSON)]
    rows += [("Claude desktop app", d) for d in DESKTOP_DIRS]
    lines = ["Looked in:"]
    for label, p in rows:
        lines.append(f"  {'found  ' if p.exists() else 'missing'}  {label}: {p}")
    if not CLAUDE_DIR.exists():
        lines.append("No Claude Code folder here. Toolbox lists what Claude Code (and the desktop app) have")
        lines.append("installed on THIS computer - install Claude Code or add agents/skills, then run it again.")
    return "\n".join(lines)


def describe(items):
    counts = {}
    for it in items:
        counts[it["type"]] = counts.get(it["type"], 0) + 1
    names = {"agent": "agent", "skill": "skill", "command": "slash command", "plugin": "plugin", "mcp": "MCP server"}
    return ", ".join(f"{v} {names.get(k, k)}{'' if v == 1 else 's'}" for k, v in sorted(counts.items())) or "nothing"


# --------------------------------------------------------------------------- optional AI summaries
AI_PROMPT = """You are cataloguing a tool installed in Claude (Anthropic's assistant). Read its definition and reply with ONLY a JSON object:
{{"summary": "2-3 plain-English sentences: what it does and when to reach for it",
  "use_cases": ["3 to 5 short, concrete situations where it helps"],
  "example_prompt": "one realistic prompt a person would type to use it"}}

Type: {type}
Name: {name}
How it is invoked: {how}
Definition:
<<<
{text}
>>>"""


def ai_enrich(items, ai_cfg):
    key = ai_cfg.get("api_key") or os.environ.get(ai_cfg.get("api_key_env", "ANTHROPIC_API_KEY"), "")
    if not key:
        WARNINGS.append("AI summaries enabled but no API key found; using built-in summaries")
        return
    try:
        cache = json.loads(AI_CACHE_FILE.read_text())
    except Exception:
        cache = {}
    model = ai_cfg.get("model", "claude-haiku-5-5")
    todo = [it for it in items if it["type"] != "mcp" and f"{model}:{it['hash']}" not in cache]

    def call(it):
        text = (it["description"] + "\n\n" + it["body"])[:24000]
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=json.dumps({"model": model, "max_tokens": 700, "messages": [{"role": "user", "content": AI_PROMPT.format(
                type=it["type"], name=it["display_name"], how=it["example"].get("how", ""), text=text)}]}).encode(),
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=90) as r:
            out = json.loads(r.read())
        raw = "".join(b.get("text", "") for b in out.get("content", []))
        m = re.search(r"\{.*\}", raw, re.S)
        return it, json.loads(m.group(0)) if m else None

    if todo:
        print(f"Generating AI summaries for {len(todo)} items with {model}…")
        failures = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for fut in concurrent.futures.as_completed([pool.submit(call, it) for it in todo]):
                try:
                    it, res = fut.result()
                    if res:
                        cache[f"{model}:{it['hash']}"] = res
                except Exception as exc:
                    failures += 1
                    if failures <= 3:
                        WARNINGS.append(f"AI summary failed: {exc}")
        CONF_DIR.mkdir(exist_ok=True)
        AI_CACHE_FILE.write_text(json.dumps(cache))
    for it in items:
        res = cache.get(f"{model}:{it['hash']}")
        if not res:
            continue
        it["summary"] = res.get("summary") or it["summary"]
        if res.get("use_cases"):
            it["use_cases"] = res["use_cases"][:6]
        if res.get("example_prompt"):
            it["example"]["prompt"] = res["example_prompt"]
        it["ai"] = True




# --------------------------------------------------------------------------- catalog store
class CatalogStore:
    """Keeps the latest catalog plus first-seen dates and a change log in a folder."""

    def __init__(self, data_dir, new_days=7.0):
        self.dir = Path(data_dir)
        self.catalog_file = self.dir / "catalog.json"
        self.state_file = self.dir / "state.json"
        self.new_days = new_days
        self.lock = threading.Lock()

    @staticmethod
    def _read(path, default):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except Exception as exc:
            print(f"warning: could not read {path}: {exc}", file=sys.stderr)
            return default

    @staticmethod
    def _write(path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def apply(self, payload):
        items = payload.get("items")
        if not isinstance(items, list):
            raise ValueError("payload.items must be a list")
        now = time.time()
        with self.lock:
            state = self._read(self.state_file, {"first_seen": {}, "history": [], "initialized": False})
            first_seen = state.get("first_seen", {})
            initial = not state.get("initialized")
            old = {i["id"]: i for i in self._read(self.catalog_file, {}).get("items", []) if "id" in i}
            new_ids, added, updated = set(), [], []
            for it in items:
                iid = it.get("id")
                if not iid:
                    continue
                new_ids.add(iid)
                if iid not in first_seen:
                    first_seen[iid] = 0 if initial else now  # first sync is the baseline, not "new"
                    if not initial:
                        added.append(it.get("name", iid))
                elif iid in old and old[iid].get("hash") != it.get("hash"):
                    updated.append(it.get("name", iid))
                it["first_seen"] = first_seen[iid] or None
            removed = [old[i].get("name", i) for i in old if i not in new_ids]
            for i in list(first_seen):
                if i not in new_ids:
                    del first_seen[i]
            history = state.get("history", [])
            if added or removed or updated or initial:
                history.insert(0, {"at": now, "initial": initial, "added": added[:200], "removed": removed[:200],
                                   "updated": updated[:200], "total": len(new_ids)})
            catalog = {
                "generated_at": payload.get("generated_at", now), "received_at": now,
                "host": payload.get("host", ""),
                "version": hashlib.sha256(json.dumps([(i.get("id"), i.get("hash"), i.get("summary")) for i in items],
                                                     sort_keys=True).encode()).hexdigest()[:16],
                "items": items,
                "divisions": payload.get("divisions") if isinstance(payload.get("divisions"), dict) else {},
                "history": history[:50], "warnings": (payload.get("warnings") or [])[:50],
            }
            self._write(self.catalog_file, catalog)
            self._write(self.state_file, {"first_seen": first_seen, "history": history[:50], "initialized": True})
        return {"ok": True, "total": len(new_ids), "added": len(added), "removed": len(removed),
                "updated": len(updated), "version": catalog["version"]}

    def read(self):
        cat = self._read(self.catalog_file, None)
        if cat is None:
            return {"items": [], "history": [], "empty": True, "version": ""}
        now = time.time()
        for it in cat.get("items", []):
            fs = it.get("first_seen")
            it["is_new"] = bool(fs) and (now - fs) < self.new_days * 86400
        return cat


class MultiHostStore:
    """Server mode: one CatalogStore per computer under <data>/hosts/<name>, merged on read."""

    def __init__(self, data_dir, new_days=7.0):
        self.dir = Path(data_dir)
        self.hosts_dir = self.dir / "hosts"
        self.new_days = new_days
        self.lock = threading.Lock()
        self.stores = {}

    @staticmethod
    def host_key(host):
        # ponytail: short hostname only, since macOS flips between .local and .localdomain
        short = (host or "").split(".")[0].strip().lower()
        return re.sub(r"[^a-z0-9_-]+", "-", short).strip("-") or "unknown"

    def _store(self, key):
        if key not in self.stores:
            self.stores[key] = CatalogStore(self.hosts_dir / key, self.new_days)
        return self.stores[key]

    def _migrate_legacy(self):
        """Before 1.2.0 the server kept a single catalog in <data>; move it into hosts/<name>."""
        old = self.dir / "catalog.json"
        if not old.exists():
            return
        host = CatalogStore._read(old, {}).get("host", "")
        dest = self.hosts_dir / self.host_key(host)
        dest.mkdir(parents=True, exist_ok=True)
        for name in ("catalog.json", "state.json"):
            if (self.dir / name).exists() and not (dest / name).exists():
                os.replace(self.dir / name, dest / name)

    def apply(self, payload):
        with self.lock:
            self._migrate_legacy()
            return self._store(self.host_key(payload.get("host", ""))).apply(payload)

    def read(self):
        with self.lock:
            self._migrate_legacy()
            keys = sorted(p.name for p in self.hosts_dir.iterdir() if (p / "catalog.json").exists()) \
                if self.hosts_dir.is_dir() else []
        cats = [(k, self._store(k).read()) for k in keys]
        if not cats:
            return {"items": [], "history": [], "empty": True, "version": "", "hosts": []}
        multi = len(cats) > 1
        out = {"items": [], "history": [], "divisions": {}, "warnings": [], "hosts": []}
        for key, cat in cats:
            name = (cat.get("host") or key).split(".")[0]
            out["hosts"].append(name)
            for it in cat.get("items", []):
                it["host"] = name
                if multi:  # ids are only unique per computer
                    it["id"] = f"{key}/{it['id']}"
            out["items"] += cat.get("items", [])
            out["history"] += [dict(e, host=name) for e in cat.get("history", [])]
            out["divisions"].update(cat.get("divisions") or {})
            out["warnings"] += [f"{name}: {w}" if multi else w for w in cat.get("warnings", [])]
        out["history"].sort(key=lambda e: e.get("at", 0), reverse=True)
        out["history"] = out["history"][:50]
        out["host"] = ", ".join(out["hosts"])
        out["received_at"] = max(c.get("received_at") or 0 for _, c in cats)
        out["generated_at"] = max(c.get("generated_at") or 0 for _, c in cats)
        out["version"] = hashlib.sha256("|".join(f"{k}:{c.get('version')}" for k, c in cats).encode()).hexdigest()[:16]
        return out


# --------------------------------------------------------------------------- web
MIME = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".json": "application/json",
        ".png": "image/png", ".ico": "image/x-icon"}


def make_handler(store, token="", refresh=None):
    """refresh: optional callable that rescans before reads (local `serve` mode)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = f"Toolbox/{VERSION}"

        def log_message(self, fmt, *args):
            if self.command == "POST" or os.environ.get("TOOLBOX_ACCESS_LOG"):
                print(time.strftime("%Y-%m-%d %H:%M:%S"), self.address_string(), fmt % args, flush=True)

        def send_bytes(self, code, body, ctype, extra=None):
            extra = dict(extra or {})
            if "gzip" in self.headers.get("Accept-Encoding", "") and len(body) > 1024 and not ctype.startswith("image/"):
                body = gzip.compress(body, 6)
                extra["Content-Encoding"] = "gzip"
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_json(self, code, obj):
            self.send_bytes(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json",
                            {"Cache-Control": "no-store"})

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/api/catalog", "/api/version") and refresh:
                refresh()
            if path == "/api/catalog":
                return self.send_json(200, store.read())
            if path == "/api/version":
                cat = store.read()
                return self.send_json(200, {"version": cat.get("version", ""), "received_at": cat.get("received_at")})
            if path == "/api/health":
                return self.send_json(200, {"ok": True, "version": VERSION, "accepts_push": bool(token)})
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            target = (WEB_DIR / rel).resolve()
            if not str(target).startswith(str(WEB_DIR.resolve())) or not target.is_file():
                return self.send_bytes(404, b"Not found", "text/plain")
            cache = "no-cache" if target.suffix == ".html" else "public, max-age=300"
            self.send_bytes(200, target.read_bytes(), MIME.get(target.suffix, "application/octet-stream"),
                            {"Cache-Control": cache})

        def do_POST(self):
            if self.path.split("?", 1)[0] != "/api/sync":
                return self.send_json(404, {"error": "not found"})
            if not token:
                return self.send_json(503, {"error": "this server does not accept pushes (SYNC_TOKEN not set)"})
            auth = self.headers.get("Authorization", "")
            supplied = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
            if not hmac.compare_digest(supplied.encode(), token.encode()):
                return self.send_json(401, {"error": "bad or missing token"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            if length <= 0 or length > 50 * 1024 * 1024:
                return self.send_json(413, {"error": "empty or too large"})
            raw = self.rfile.read(length)
            try:
                if self.headers.get("Content-Encoding", "") == "gzip":
                    raw = gzip.decompress(raw)
                result = store.apply(json.loads(raw))
            except Exception as exc:
                return self.send_json(400, {"error": str(exc)})
            print(time.strftime("%Y-%m-%d %H:%M:%S"), "sync:", result, flush=True)
            self.send_json(200, result)

    return Handler


def build_html(catalog, out_path):
    """One self-contained page: CSS, JS and the catalog data inlined."""
    page = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    marked = (WEB_DIR / "marked.min.js").read_text(encoding="utf-8")
    app = (WEB_DIR / "app.js").read_text(encoding="utf-8")
    data = json.dumps(catalog, ensure_ascii=False).replace("</", "<\\/").replace("<!--", "<\\!--")
    safe = lambda s: s.replace("</script", "<\\/script")
    page = page.replace('<link rel="stylesheet" href="styles.css">', f"<style>\n{css}\n</style>")
    page = page.replace('<script src="marked.min.js"></script>', f"<script>{safe(marked)}</script>")
    page = page.replace('<script src="app.js"></script>',
                        f'<script>window.TOOLBOX_DATA = {data};</script>\n<script>{safe(app)}</script>')
    out_path.write_text(page, encoding="utf-8")


# --------------------------------------------------------------------------- push
def push(cfg, payload):
    if not cfg.get("server_url"):
        sys.exit(f'No "server_url" in {CONF_FILE}. Set it to your Toolbox server, e.g. http://192.168.1.10:{DEFAULT_PORT}')
    if not cfg.get("token"):
        sys.exit(f'No "token" in {CONF_FILE}. It must match SYNC_TOKEN on the server.')
    url = cfg["server_url"].rstrip("/") + "/api/sync"
    body = gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "Content-Encoding": "gzip", "Authorization": f"Bearer {cfg['token']}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        sys.exit(f"Server rejected the sync ({e.code}): {e.read().decode(errors='replace')[:300]}")
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach {url}: {e.reason}")


# --------------------------------------------------------------------------- commands
def cmd_scan(cfg, args):
    payload = build_payload(cfg)
    print(f"Found {describe(payload['items'])}")
    if not payload["items"]:
        print(locations_report())
    for w in payload["warnings"][:10]:
        print("  note:", w)
    if args.out:
        Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=1))
        print("Wrote", args.out)


def cmd_push(cfg, args):
    t0 = time.time()
    payload = build_payload(cfg)
    print(f"Found {describe(payload['items'])} in {time.time() - t0:.1f}s")
    if not payload["items"]:
        print(locations_report())
    for w in payload["warnings"][:10]:
        print("  note:", w)
    fingerprint = content_hash(json.dumps(payload["items"], sort_keys=True, default=str))
    last = {}
    try:
        last = json.loads(STATE_FILE.read_text())
    except Exception:
        pass
    if not args.force and last.get("fingerprint") == fingerprint and time.time() - last.get("at", 0) < 86400:
        print("No changes since last push - skipping (use --force to push anyway).")
        return
    res = push(cfg, payload)
    CONF_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"fingerprint": fingerprint, "at": time.time()}))
    print(f"Pushed to {cfg['server_url']}: {res.get('total')} items "
          f"(+{res.get('added', 0)} new, -{res.get('removed', 0)} removed, {res.get('updated', 0)} changed)")


def local_store():
    return CatalogStore(CONF_DIR / "local")


def cmd_html(cfg, args):
    store = local_store()
    payload = build_payload(cfg)
    store.apply(payload)
    out = Path(args.output).expanduser() if args.output else HOME / "toolbox.html"
    build_html(store.read(), out)
    print(f"Found {describe(payload['items'])}")
    if not payload["items"]:
        print(locations_report())
    print(f"Wrote {out}")
    if args.open:
        webbrowser.open(out.resolve().as_uri())


def cmd_serve(cfg, args):
    store = local_store()
    state = {"at": 0.0}
    lock = threading.Lock()

    def refresh(force=False):
        with lock:
            if force or time.time() - state["at"] > args.interval:
                store.apply(build_payload(cfg))
                state["at"] = time.time()

    refresh(force=True)
    print(f"Found {describe(store.read()['items'])}")
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    url = f"http://localhost:{args.port}"
    print(f"Toolbox running at {url}" + (" (also reachable from your network)" if args.lan else "") + " - Ctrl+C to stop")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    ThreadingHTTPServer((host, args.port), make_handler(store, refresh=refresh)).serve_forever()


def cmd_server(cfg, args):
    data_dir = Path(os.environ.get("DATA_DIR", args.data))
    token = os.environ.get("SYNC_TOKEN", "").strip()
    port = int(os.environ.get("PORT", args.port))
    store = MultiHostStore(data_dir, float(os.environ.get("NEW_DAYS", "7")))
    data_dir.mkdir(parents=True, exist_ok=True)
    if not token:
        print("WARNING: SYNC_TOKEN not set - the site will load but nothing can push to it.", flush=True)
    print(f"Toolbox server {VERSION} on :{port}, data in {data_dir}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(store, token=token)).serve_forever()


def main():
    ap = argparse.ArgumentParser(prog="toolbox", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"toolbox {VERSION}")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("scan", help="print what is installed")
    p.add_argument("--out", help="also write the catalog JSON here")
    p = sub.add_parser("html", help="write a self-contained toolbox.html")
    p.add_argument("-o", "--output", help="output file (default ~/toolbox.html)")
    p.add_argument("--open", action="store_true", help="open it in your browser")
    p = sub.add_parser("serve", help="run the site locally, always up to date")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--lan", action="store_true", help="listen on all interfaces, not just localhost")
    p.add_argument("--interval", type=float, default=15, help="rescan at most every N seconds (default 15)")
    p.add_argument("--open", action="store_true", help="open it in your browser")
    p = sub.add_parser("push", help="send the inventory to a Toolbox server")
    p.add_argument("--force", action="store_true", help="push even if nothing changed")
    p = sub.add_parser("server", help="receive pushes and host the site (Docker)")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--data", default="/data")
    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return
    cfg = load_config()
    try:
        {"scan": cmd_scan, "html": cmd_html, "serve": cmd_serve, "push": cmd_push, "server": cmd_server}[args.cmd](cfg, args)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
