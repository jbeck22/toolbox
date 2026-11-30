# Changelog

All notable changes to Toolbox. Versions follow [semantic versioning](https://semver.org/).

## 1.2.0 (2026-11-30)
- **Several computers, one server:** the server keeps a separate list for each computer that pushes to it (by short hostname, so `.local` and `.localdomain` count as the same Mac). The site adds a **Computer** filter when more than one computer has pushed, and shows the computer in each item's details and in Recent changes.
- Upgrading moves the server's existing list into `/data/hosts/<name>/` automatically. To remove a computer, delete its folder there.
- CI tests the per-computer server store.

## 1.1.3 (2026-11-30)
- The page header says "1 item" instead of "1 items".

## 1.1.2 (2026-11-30)
- **Fix (Windows):** files saved with a byte-order mark (Notepad, PowerShell 5.1 `Set-Content -Encoding utf8`) are read correctly. Before, their name and description were ignored and agents saved this way didn't appear.
- The scan summary uses singular words for one item ("1 skill").
- CI tests Windows files with a byte-order mark and CRLF line endings.

## 1.1.1 (2026-11-30)
- **Fix (Windows):** finds the Microsoft Store build of the Claude desktop app, which keeps its files in `%LOCALAPPDATA%\Packages\*Claude*\LocalCache\Roaming\Claude`.
- When nothing is found, `scan`, `html` and `push` list the folders they checked.
- The standalone page explains an empty catalog instead of asking for a push.
- README: Windows PowerShell steps that don't use `&&`.
- CI tests the Microsoft Store location on Windows.

## 1.1.0 (2026-11-29)
First public release.
- `toolbox.py` with `html` (one self-contained page), `serve` (live local site), `push`, `server` and `scan`.
- Scans Claude Code agents, skills, slash commands, plugins, project-level `.claude/` folders, Claude Desktop skills and MCP servers. MCP secrets are hidden.
- Web UI: search, filters by type, location and agency-agents division, NEW badges, change log, example prompts, full definitions, light and dark mode.
- `install.sh` and `uninstall.sh` for macOS (launchd) and Linux (systemd), in local or push mode. Reuses settings from the earlier `~/.claude-catalog` version.
- Docker image for amd64 and arm64 at `ghcr.io/jbeck22/toolbox`, plus an Unraid template and `docker-compose.yml`.
- Claude Code plugin with a `/toolbox` command.
- Tests on macOS, Linux and Windows.
