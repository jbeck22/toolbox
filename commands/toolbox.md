---
description: Open a browsable catalog of every agent, skill, slash command, plugin and MCP server you have installed
argument-hint: "[html | serve | scan]"
allowed-tools: Bash(python3:*), Bash(python:*), Bash(find:*), Bash(ls:*)
---

Build the user's Toolbox catalog with the `toolbox.py` script that ships with this plugin.

1. Locate the script. Use `${CLAUDE_PLUGIN_ROOT}/toolbox.py` if that path exists. Otherwise find it with
   `find ~/.claude/plugins -name toolbox.py -path "*toolbox*" 2>/dev/null | head -1`.
2. Run it according to the argument, which is "$ARGUMENTS" (default `html` when empty):
   - `html` (default): `python3 <script> html --open`. This writes `~/toolbox.html`, a single self-contained page, and opens it.
   - `serve`: start `python3 <script> serve --open` in the background, so the user gets a live site at http://localhost:8590 that refreshes as things are installed. Tell them it keeps running until they stop it.
   - `scan`: `python3 <script> scan` and summarize the counts in a sentence.
   If `python3` is not found, try `python`.
3. Reply in one or two sentences: what was found (the script prints the counts) and where to open it. Don't list the items; the page does that.
