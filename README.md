# Toolbox for Claude

**A searchable catalog of everything you have installed in Claude.** That covers Claude Code agents, skills, slash commands, plugins and MCP servers, plus skills the Claude Desktop app keeps locally. Each one gets a card with a plain-English summary, highlights from its definition, a copy-ready example of how to use it, and the full definition file.

It reads *your* computer, so everyone who installs it sees their own setup.

![Toolbox](docs/screenshot.png)

- Search across names, descriptions and full definition text (press `/`)
- Filter by type, by where it's installed (all projects, a plugin, one project, Claude Desktop) and by [agency-agents](https://github.com/msitarzewski/agency-agents) division
- **NEW** badges and a change log when you install or remove things
- Light and dark mode, works on a phone
- MCP secrets stay private: environment values, headers, tokens and URL query strings are never included
- One Python file using only the standard library (Python 3.9+), no dependencies

---

## Pick how you want to run it

| | Best for | Updates |
|---|---|---|
| **1. Single file** | A quick look, or sending a snapshot to someone | Re-run to refresh |
| **2. Local site** | Day-to-day use on your own computer | Automatic |
| **3. Home server** (Docker / Unraid) | Viewing from any device, a Homarr/dashboard tile | Automatic, pushed from your computer |
| **Claude Code plugin** | Typing `/toolbox` inside Claude Code | When you run it |

### 1. Single file, no install

```bash
git clone https://github.com/jbeck22/toolbox && cd toolbox
python3 toolbox.py html --open
```

This writes `~/toolbox.html`, one self-contained page with your catalog built in, and opens it. You can email it or keep it anywhere.

**Windows (PowerShell):** run the commands one at a time, because Windows PowerShell 5.1 doesn't accept `&&`:

```powershell
git clone https://github.com/jbeck22/toolbox
cd toolbox
python toolbox.py html --open
```

Toolbox only lists what's installed on the computer you run it on. If it says "Found nothing", it prints which folders it checked. Usually that means Claude Code isn't installed on that machine, or no agents or skills have been added there yet.

### 2. Local site, always up to date (macOS / Linux)

```bash
git clone https://github.com/jbeck22/toolbox && cd toolbox
./install.sh
```

Toolbox runs in the background at **http://localhost:8590** and starts at login. It re-scans when you load the page, so anything you install shows up on the next refresh. To reach it from your phone, add `--lan`.

When the repo is public, this one-liner does the same without cloning:

```bash
curl -fsSL https://raw.githubusercontent.com/jbeck22/toolbox/main/install.sh | bash
```

### 3. Home server (Docker, Unraid, NAS)

The server hosts the site. A small background job on your computer sends it your inventory whenever something changes.

**On the server:**

```bash
TOKEN=$(openssl rand -hex 24); echo "Your token: $TOKEN"
docker run -d --name toolbox --restart unless-stopped \
  -p 8590:8000 \
  -e SYNC_TOKEN=$TOKEN \
  -v /path/to/appdata/toolbox:/data \
  ghcr.io/jbeck22/toolbox:latest
```

Or use [`docker-compose.yml`](docker-compose.yml). For **Unraid**, save [`unraid/toolbox.xml`](unraid/toolbox.xml) to `/boot/config/plugins/dockerMan/templates-user/my-toolbox.xml`, then go to **Docker → Add Container → toolbox** and fill in `SYNC_TOKEN`.

**On your computer** (use the same token):

```bash
./install.sh --server http://YOUR-SERVER:8590 --token YOUR_TOKEN
```

Your computer now pushes an update whenever you change `~/.claude/agents`, `skills`, `commands`, `plugins`, `settings.json` or the Claude Desktop config. It also pushes at login and every 30 minutes. Open pages refresh themselves.

**Several computers:** run the same install on each one with the same server and token. The server keeps a separate list for each computer, named by its hostname, and the site gets a **Computer** filter. To drop a computer you no longer use, delete its folder under `/data/hosts/` on the server.

> The image is built for `linux/amd64` and `linux/arm64` by GitHub Actions on every push to `main`. While the repo or package is private, run `docker login ghcr.io` on the server first, or build locally with `docker build -t toolbox .`.

### Claude Code plugin

```
/plugin marketplace add jbeck22/toolbox
/plugin install toolbox@toolbox
```

Then type `/toolbox` (or `/toolbox serve`) in any Claude Code session.

---

## Commands

```
toolbox html  [-o FILE] [--open]          self-contained page (default ~/toolbox.html)
toolbox serve [--port 8590] [--lan] [--open]   local live site
toolbox push  [--force]                   send to a Toolbox server
toolbox scan  [--out catalog.json]        print counts / save raw JSON
toolbox server                            what the Docker image runs
```

`install.sh` puts the command at `~/.toolbox/bin/toolbox`, linked into `~/.local/bin` if that folder exists. From a clone you can also run `python3 toolbox.py …` directly.

## What it scans

| Location | Shown as |
|---|---|
| `~/.claude/agents/**/*.md` | Agents, available in every project |
| `~/.claude/skills/*/SKILL.md` | Skills (also usable as `/skill-name`) |
| `~/.claude/commands/**/*.md` | Slash commands (`git/commit.md` → `/git:commit`) |
| Installed plugins (`~/.claude/plugins/installed_plugins.json`) | The plugin, plus each agent, skill and command it bundles |
| `.claude/` inside projects Claude Code knows about (from `~/.claude.json`) | Project-only agents, skills and commands |
| Claude Desktop app data folder | Skills it stores locally (best effort) |
| `~/.claude.json`, `claude_desktop_config.json` | MCP servers: names, commands and URLs only |

`CLAUDE_CONFIG_DIR` is respected.

## Settings: `~/.toolbox/config.json`

```json
{
  "server_url": "",
  "token": "",
  "agency_repo": "~/agency-agents",
  "scan_known_projects": true,
  "project_roots": [],
  "scan_desktop_app": true,
  "extra_skill_dirs": [],
  "extra_agent_dirs": [],
  "include_bodies": true,
  "ai_summaries": { "enabled": false, "model": "claude-haiku-5-5", "api_key_env": "ANTHROPIC_API_KEY", "api_key": "" }
}
```

- **`agency_repo`**: if you installed agents from a clone of agency-agents, point this at the clone to get division filters.
- **`project_roots`**: folders whose sub-folders are projects, for projects Claude Code hasn't opened yet.
- **`include_bodies`**: set to `false` to leave out the full text of definitions. Search then covers only names and descriptions.
- **`ai_summaries`**: set `enabled` to `true` to have Claude write a short summary, a "good for" list and a realistic example prompt for each item, using your Anthropic API key. Results are cached by file contents in `~/.toolbox/ai_cache.json`, so only new or changed items are sent. A few hundred items on Haiku costs cents.

## Privacy

- Everything stays on your computer or on a server you run. Toolbox makes no outside calls unless you turn on `ai_summaries`.
- Pushing to a server needs `SYNC_TOKEN`. Reading the site does not. The site is meant for your LAN, so if you expose it to the internet, put authentication in front (Cloudflare Access, NPM basic auth and so on).
- The full text of agent, skill and command files is included unless `include_bodies` is `false`, so don't keep secrets in them.

## Uninstall

```bash
./uninstall.sh            # remove the background job, keep settings
./uninstall.sh --purge    # also delete ~/.toolbox
```

Upgrading from the first version (`~/.claude-catalog`)? Run `./install.sh`. It reuses your existing server URL and token and removes the old background job.

## Changes

See [CHANGELOG.md](CHANGELOG.md).

## License

MIT. Not affiliated with Anthropic. "Claude" is a trademark of Anthropic.
