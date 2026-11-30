(() => {
  "use strict";

  const TYPES = [
    { key: "all", label: "Everything" },
    { key: "agent", label: "Agents", one: "Agent", color: "--agent" },
    { key: "skill", label: "Skills", one: "Skill", color: "--skill" },
    { key: "command", label: "Slash commands", one: "Slash command", color: "--command" },
    { key: "plugin", label: "Plugins", one: "Plugin", color: "--plugin" },
    { key: "mcp", label: "MCP servers", one: "MCP server", color: "--mcp" },
  ];
  const TYPE = Object.fromEntries(TYPES.map(t => [t.key, t]));
  const FALLBACK_EMOJI = { agent: "🤖", skill: "🧩", command: "⌘", plugin: "📦", mcp: "🔌" };

  const state = { items: [], byId: new Map(), divisions: {}, version: "", type: "all", scopes: new Set(), divs: new Set(), hostSel: new Set(), hosts: [],
    q: "", sort: "name", onlyNew: false, history: [], receivedAt: null };

  const STATIC = !!window.TOOLBOX_DATA;
  const $ = s => document.querySelector(s);
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v == null || v === false) continue;
      if (k === "class") n.className = v;
      else if (k === "style") n.setAttribute("style", v);
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else n.setAttribute(k, v === true ? "" : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) n.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    return n;
  };
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };

  // ---------------------------------------------------------------- theme
  const applyTheme = t => { if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme; };
  applyTheme(store.get("ct-theme"));
  $("#themeBtn").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    const next = dark ? "light" : "dark";
    applyTheme(next); store.set("ct-theme", next);
  });

  // ---------------------------------------------------------------- helpers
  const ago = ts => {
    if (!ts) return "never";
    const s = Math.max(0, Date.now() / 1000 - ts);
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} hr ago`;
    return `${Math.round(s / 86400)} days ago`;
  };
  const fmtDate = ts => new Date(ts * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const divLabel = d => (state.divisions[d] && state.divisions[d].label) || (d || "").replace(/-/g, " ").replace(/\b\w/g, c => c.toUpperCase());
  const divColor = d => (state.divisions[d] && state.divisions[d].color) || "var(--ink-3)";
  const typeColor = t => `var(${(TYPE[t] && TYPE[t].color) || "--ink-3"})`;
  const prettyName = it => {
    const n = it.display_name || it.name;
    if (it.type === "agent" && /^[a-z0-9-]+$/.test(n)) return n.replace(/-/g, " ").replace(/\b\w/g, c => c.toUpperCase());
    return n;
  };
  const toast = (msg, action) => {
    const t = $("#toast");
    t.replaceChildren(el("span", {}, msg), action ? el("button", { onclick: () => { action.fn(); t.hidden = true; } }, action.label) : "");
    t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), action ? 9000 : 2200);
  };
  const copy = async (text, btn) => {
    try { await navigator.clipboard.writeText(text); }
    catch {
      const ta = el("textarea", { style: "position:fixed;opacity:0" }); ta.value = text; document.body.append(ta); ta.select();
      try { document.execCommand("copy"); } catch { /* ignore */ } ta.remove();
    }
    if (btn) { const o = btn.textContent; btn.textContent = "Copied"; setTimeout(() => (btn.textContent = o), 1400); }
  };
  const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const highlight = (text, terms) => {
    if (!terms.length || !text) return document.createTextNode(text || "");
    const re = new RegExp(`(${terms.map(esc).join("|")})`, "ig");
    const frag = document.createDocumentFragment();
    let last = 0;
    text.replace(re, (m, _g, i) => { frag.append(text.slice(last, i), el("mark", {}, m)); last = i + m.length; return m; });
    frag.append(text.slice(last));
    return frag;
  };

  // Markdown from local files: render, then strip anything executable.
  const renderMarkdown = md => {
    const box = el("div", { class: "md" });
    if (!window.marked) { box.append(el("pre", {}, md)); return box; }
    const doc = new DOMParser().parseFromString(marked.parse(md, { gfm: true, breaks: false }), "text/html");
    doc.querySelectorAll("script,style,iframe,object,embed,link,meta,form").forEach(n => n.remove());
    doc.querySelectorAll("*").forEach(n => {
      for (const a of [...n.attributes]) {
        if (/^on/i.test(a.name) || (/^(href|src|xlink:href)$/i.test(a.name) && /^\s*(javascript|data):/i.test(a.value))) n.removeAttribute(a.name);
      }
      if (n.tagName === "A") { n.setAttribute("target", "_blank"); n.setAttribute("rel", "noopener noreferrer"); }
    });
    box.append(...doc.body.childNodes);
    return box;
  };

  // ---------------------------------------------------------------- filtering
  const terms = () => state.q.toLowerCase().split(/\s+/).filter(Boolean);
  const score = (it, ts) => {
    if (!ts.length) return 1;
    const name = (prettyName(it) + " " + it.name).toLowerCase();
    const meta = [it.description, it.summary, it.vibe, it.scope, it.division && divLabel(it.division), (it.highlights || []).join(" "),
      (it.use_cases || []).join(" "), it.plugin].join(" ").toLowerCase();
    const body = (it._bodyLower ||= (it.body || "").toLowerCase());
    let s = 0;
    for (const t of ts) {
      if (name.includes(t)) s += name.startsWith(t) ? 12 : 8;
      else if (meta.includes(t)) s += 4;
      else if (body.includes(t)) s += 1;
      else return 0;
    }
    return s;
  };
  const passType = it => state.type === "all" || it.type === state.type;
  const passScope = it => !state.scopes.size || state.scopes.has(it.scope);
  const passDiv = it => !state.divs.size || state.divs.has(it.division || "_none");
  const passNew = it => !state.onlyNew || it.is_new;
  const passHost = it => !state.hostSel.size || state.hostSel.has(it.host);
  const multiHost = () => state.hosts.length > 1;

  const filtered = () => {
    const ts = terms();
    const out = [];
    for (const it of state.items) {
      if (!passType(it) || !passHost(it) || !passScope(it) || !passDiv(it) || !passNew(it)) continue;
      const s = score(it, ts);
      if (s) out.push([s, it]);
    }
    const byName = (a, b) => prettyName(a).localeCompare(prettyName(b), undefined, { sensitivity: "base" });
    out.sort((A, B) => {
      if (ts.length && B[0] !== A[0]) return B[0] - A[0];
      const a = A[1], b = B[1];
      if (state.sort === "new") return (b.first_seen || 0) - (a.first_seen || 0) || (b.mtime || 0) - (a.mtime || 0) || byName(a, b);
      if (state.sort === "type") return TYPES.findIndex(t => t.key === a.type) - TYPES.findIndex(t => t.key === b.type) || byName(a, b);
      return byName(a, b);
    });
    return out.map(x => x[1]);
  };

  // ---------------------------------------------------------------- rendering
  function renderTabs() {
    const counts = { all: state.items.length };
    for (const it of state.items) counts[it.type] = (counts[it.type] || 0) + 1;
    $("#typeTabs").replaceChildren(...TYPES.filter(t => t.key === "all" || counts[t.key]).map(t =>
      el("button", { class: "tab", "aria-pressed": String(state.type === t.key), onclick: () => { state.type = t.key; state.divs.clear(); update(); } },
        t.color ? el("i", { style: `background:var(${t.color})` }) : "", el("b", {}, counts[t.key] || 0), el("span", {}, t.label))));
  }

  function renderFacets() {
    const scopeCounts = new Map(), divCounts = new Map(), hostCounts = new Map(state.hosts.map(h => [h, 0]));
    for (const it of state.items) {
      if (!passType(it) || !passNew(it)) continue;
      if (passScope(it) && passDiv(it)) hostCounts.set(it.host, (hostCounts.get(it.host) || 0) + 1);
      if (!passHost(it)) continue;
      if (passDiv(it)) scopeCounts.set(it.scope, (scopeCounts.get(it.scope) || 0) + 1);
      if (passScope(it) && it.type === "agent") divCounts.set(it.division || "_none", (divCounts.get(it.division || "_none") || 0) + 1);
    }
    for (const s of state.scopes) if (!scopeCounts.has(s)) scopeCounts.set(s, 0);
    $("#hostSection").hidden = !multiHost();
    if (multiHost()) $("#hostFilters").replaceChildren(...[...hostCounts].map(([h, n]) => checkbox(h, n, state.hostSel.has(h),
      on => { on ? state.hostSel.add(h) : state.hostSel.delete(h); update(); })));
    const scopeOrder = s => (s.startsWith("Claude Code") ? 0 : s === "Claude Desktop" ? 1 : s === "Plugins" ? 2 : s.startsWith("Plugin:") ? 3 : s.startsWith("Project:") ? 4 : 5);
    const scopes = [...scopeCounts].sort((a, b) => scopeOrder(a[0]) - scopeOrder(b[0]) || a[0].localeCompare(b[0]));
    $("#scopeFilters").replaceChildren(...scopes.map(([s, n]) => checkbox(s.replace(/^Claude Code \(user\)$/, "Claude Code (all projects)"), n, state.scopes.has(s),
      on => { on ? state.scopes.add(s) : state.scopes.delete(s); update(); })));
    const showDiv = (state.type === "all" || state.type === "agent") && [...divCounts.keys()].some(k => k !== "_none");
    $("#divSection").hidden = !showDiv;
    if (showDiv) {
      const divs = [...divCounts].sort((a, b) => (a[0] === "_none") - (b[0] === "_none") || divLabel(a[0]).localeCompare(divLabel(b[0])));
      $("#divFilters").replaceChildren(...divs.map(([d, n]) => checkbox(d === "_none" ? "Other / custom" : divLabel(d), n, state.divs.has(d),
        on => { on ? state.divs.add(d) : state.divs.delete(d); update(); }, d === "_none" ? "var(--ink-3)" : divColor(d))));
    }
  }

  function checkbox(label, n, checked, onchange, swatch) {
    const input = el("input", { type: "checkbox" }); input.checked = checked;
    input.addEventListener("change", () => onchange(input.checked));
    return el("label", { class: "check" }, input, swatch ? el("span", { class: "sw", style: `background:${swatch}` }) : "", el("span", {}, label), el("span", { class: "n" }, n));
  }

  function card(it, ts) {
    const tags = [el("span", { class: "tag type" }, TYPE[it.type] ? TYPE[it.type].one : it.type)];
    if (it.is_new) tags.push(el("span", { class: "tag new" }, "NEW"));
    if (it.division) tags.push(el("span", { class: "tag" }, divLabel(it.division)));
    else if (it.scope && !it.scope.startsWith("Claude Code")) tags.push(el("span", { class: "tag" }, it.plugin || it.app || it.scope));
    if (it.enabled === false) tags.push(el("span", { class: "tag off" }, "disabled"));
    return el("button", { class: "card", style: `--tc:${typeColor(it.type)}`, onclick: () => openItem(it.id) },
      el("div", { class: "card-top" }, el("div", { class: "emoji", "aria-hidden": "true" }, it.emoji || FALLBACK_EMOJI[it.type] || "•"),
        el("h3", {}, highlight(it.type === "command" ? "/" + it.name : prettyName(it), ts))),
      el("p", { class: "desc" }, highlight(it.description || "No description provided.", ts)),
      el("div", { class: "meta" }, tags));
  }

  function renderGrid() {
    const list = filtered(), ts = terms();
    const grid = $("#grid"), empty = $("#empty");
    const frag = document.createDocumentFragment();
    list.forEach(it => frag.append(card(it, ts)));
    grid.replaceChildren(frag);
    const active = state.q || state.hostSel.size || state.scopes.size || state.divs.size || state.onlyNew;
    $("#count").textContent = `${list.length} of ${state.items.length} shown`;
    $("#clearBtn").hidden = !active;
    empty.hidden = list.length > 0;
    if (!list.length) {
      empty.replaceChildren(state.items.length
        ? el("div", {}, "Nothing matches. ", el("button", { class: "link", onclick: clearFilters }, "Clear filters"))
        : STATIC
          ? el("div", {}, el("p", {}, el("b", {}, "Nothing installed was found on this computer.")),
              el("p", {}, "Toolbox lists the agents, skills, slash commands, plugins and MCP servers that Claude Code and the Claude desktop app have installed here (", el("code", {}, "~/.claude"), " and the desktop app's settings)."),
              el("p", {}, "Run ", el("code", {}, "toolbox.py scan"), " to see which folders were checked."))
          : el("div", {}, el("p", {}, el("b", {}, "No inventory yet.")),
              el("p", {}, "On the computer with Claude installed, run ", el("code", {}, "python3 toolbox.py push"), " (or wait for the next automatic sync)."),
              el("p", {}, "Setup steps: github.com/jbeck22/toolbox")));
    }
  }

  function renderNewStrip() {
    const fresh = state.items.filter(i => i.is_new).sort((a, b) => b.first_seen - a.first_seen);
    const strip = $("#newStrip");
    strip.hidden = !fresh.length || state.onlyNew;
    if (!fresh.length) return;
    const shown = fresh.slice(0, 14);
    strip.replaceChildren(el("h3", {}, `New this week · ${fresh.length}`),
      el("div", { class: "chips" }, shown.map(it => el("button", { class: "chip", onclick: () => openItem(it.id) }, `${it.emoji || FALLBACK_EMOJI[it.type]} ${prettyName(it)}`)),
        fresh.length > shown.length ? el("button", { class: "chip", onclick: () => { $("#onlyNew").checked = true; state.onlyNew = true; update(); } }, `+${fresh.length - shown.length} more`) : ""));
  }

  function renderHistory() {
    const h = state.history.filter(e => !e.initial).slice(0, 8);
    $("#historySection").hidden = !h.length;
    $("#history").replaceChildren(...h.map(e => el("li", {}, el("time", {}, fmtDate(e.at) + (multiHost() && e.host ? ` · ${e.host}` : "")),
      e.added.length ? el("div", { class: "add" }, `+ ${e.added.slice(0, 3).join(", ")}${e.added.length > 3 ? ` and ${e.added.length - 3} more` : ""}`) : "",
      e.removed.length ? el("div", { class: "rem" }, `− ${e.removed.slice(0, 3).join(", ")}${e.removed.length > 3 ? ` and ${e.removed.length - 3} more` : ""}`) : "",
      e.updated.length ? el("div", {}, `~ ${e.updated.length} updated`) : "")));
  }

  function renderHeader() {
    $("#syncInfo").textContent = STATIC
      ? `Snapshot of ${state.host || "this computer"} · ${state.receivedAt ? fmtDate(state.receivedAt) : ""} · ${state.items.length} item${state.items.length === 1 ? "" : "s"}`
      : state.receivedAt
        ? `Updated ${ago(state.receivedAt)}${state.host ? ` from ${state.host}` : ""} · ${state.items.length} item${state.items.length === 1 ? "" : "s"}`
        : "Waiting for the first sync";
  }

  function update() { renderTabs(); renderFacets(); renderGrid(); renderNewStrip(); }
  function clearFilters() {
    state.q = ""; $("#q").value = ""; state.scopes.clear(); state.divs.clear(); state.hostSel.clear(); state.onlyNew = false; $("#onlyNew").checked = false; update();
  }

  // ---------------------------------------------------------------- drawer
  function codeBlock(label, text) {
    const btn = el("button", { class: "copy", onclick: e => copy(text, e.currentTarget) }, "Copy");
    return el("div", { class: "code" }, el("span", { class: "lbl" }, label), text, btn);
  }

  function openItem(id, push = true) {
    const it = state.byId.get(id);
    if (!it) return;
    if (push) history.replaceState(null, "", "#item=" + encodeURIComponent(id));
    const d = $("#drawer");
    d.style.setProperty("--tc", typeColor(it.type));
    $("#dEmoji").textContent = it.emoji || FALLBACK_EMOJI[it.type] || "•";
    $("#dKicker").textContent = [TYPE[it.type] ? TYPE[it.type].one : it.type, it.division && divLabel(it.division), it.is_new && "New"].filter(Boolean).join(" · ");
    $("#dTitle").textContent = it.type === "command" ? "/" + it.name : prettyName(it);

    const body = [];
    body.push(el("h4", {}, "What it does"), el("p", { class: "lede" }, it.summary || it.description || "No description provided."));
    if (it.vibe) body.push(el("p", { class: "vibe" }, it.vibe));
    if (it.ai) body.push(el("div", { class: "ai-note" }, "Summary generated by Claude from the definition file."));

    const good = (it.use_cases && it.use_cases.length ? it.use_cases : it.highlights) || [];
    if (good.length) body.push(el("h4", {}, it.use_cases ? "Good for" : "Highlights"), el("ul", { class: "bul" }, good.map(g => el("li", {}, g))));

    const ex = it.example || {};
    if (ex.prompt || ex.slash) {
      const box = el("div", { class: "howto" }, ex.how ? el("p", {}, ex.how) : "");
      if (ex.slash) box.append(codeBlock("Slash command", ex.slash));
      if (ex.prompt) box.append(codeBlock(it.type === "command" ? "Type this" : "Example prompt", ex.prompt));
      body.push(el("h4", {}, "How to use it"), box);
    }

    if (it.type === "plugin") {
      const kids = state.items.filter(x => x.plugin === it.plugin && x.host === it.host && x.id !== it.id);
      if (kids.length) body.push(el("h4", {}, "Included in this plugin"),
        el("div", { class: "toc" }, kids.map(k => el("button", { class: "chip", onclick: () => openItem(k.id) }, `${FALLBACK_EMOJI[k.type]} ${k.type === "command" ? "/" + k.name : prettyName(k)}`))));
    }

    const facts = [["Installed in", it.scope === "Claude Code (user)" ? "Claude Code — available in every project" : it.scope]];
    if (multiHost()) facts.push(["Computer", it.host]);
    if (it.app) facts.push(["App", it.app]);
    if (it.plugin) facts.push(["Plugin", `${it.plugin}${it.marketplace ? ` (${it.marketplace})` : ""}${it.enabled === false ? " — disabled" : ""}`]);
    if (it.model) facts.push(["Model", it.model]);
    if (it.tools && it.tools.length) facts.push(["Tools allowed", it.tools.join(", ")]);
    if (it.argument_hint) facts.push(["Arguments", it.argument_hint]);
    if (it.bundled_files && it.bundled_files.length) facts.push(["Bundled files", it.bundled_files.join(", ")]);
    if (it.type !== "mcp") facts.push(["File", el("code", {}, it.path)]);
    if (it.mtime) facts.push(["File modified", fmtDate(it.mtime)]);
    if (it.first_seen) facts.push(["First seen", fmtDate(it.first_seen)]);
    body.push(el("h4", {}, "Details"), el("dl", { class: "facts" }, facts.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])));

    if (it.headings && it.headings.length > 2) body.push(el("h4", {}, "Sections in the definition"), el("div", { class: "toc" }, it.headings.slice(0, 24).map(h => el("span", { class: "tag" }, h))));
    if (it.body && it.body.trim()) {
      const det = el("details", { class: "full" }, el("summary", {}, it.type === "mcp" ? "Configuration" : "Full definition"));
      det.addEventListener("toggle", () => { if (det.open && det.childElementCount === 1) det.append(renderMarkdown(it.body + (it.body_truncated ? "\n\n*…truncated*" : ""))); }, { once: false });
      body.push(el("h4", {}, "Source"), det);
    }
    $("#dBody").replaceChildren(...body);
    $("#dBody").scrollTop = 0;
    d.classList.add("open"); d.setAttribute("aria-hidden", "false"); $("#scrim").hidden = false;
    $("#closeBtn").focus({ preventScroll: true });
  }

  function closeDrawer() {
    const d = $("#drawer");
    d.classList.remove("open"); d.setAttribute("aria-hidden", "true"); $("#scrim").hidden = true;
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
  }

  // ---------------------------------------------------------------- data
  function ingest(data) {
    state.items = data.items || [];
    state.byId = new Map(state.items.map(i => [i.id, i]));
    state.divisions = (data.divisions && data.divisions.divisions) || data.divisions || {};
    state.version = data.version || "";
    state.history = data.history || [];
    state.receivedAt = data.received_at || null;
    state.host = data.host || "";
    state.hosts = data.hosts || (data.host ? [data.host] : []);
    for (const h of [...state.hostSel]) if (!state.hosts.includes(h)) state.hostSel.delete(h);
    if (STATIC) {
      const now = Date.now() / 1000;
      state.items.forEach(i => { i.is_new = !!i.first_seen && now - i.first_seen < 7 * 86400; });
    }
  }

  async function load(silent) {
    let data;
    if (STATIC) data = window.TOOLBOX_DATA;
    else {
      try {
        const r = await fetch("api/catalog", { cache: "no-store" });
        data = await r.json();
      } catch (e) {
        $("#syncInfo").textContent = "Could not reach the server";
        return;
      }
    }
    const prevIds = new Set(state.items.map(i => i.id));
    ingest(data);
    renderHeader(); renderHistory(); update();
    if (silent) {
      const added = state.items.filter(i => !prevIds.has(i.id)).length;
      toast(added ? `Catalog updated — ${added} new` : "Catalog updated");
    }
  }

  async function poll() {
    try {
      const r = await fetch("api/version", { cache: "no-store" });
      const v = await r.json();
      if (v.version && v.version !== state.version) await load(true);
      else { state.receivedAt = v.received_at || state.receivedAt; renderHeader(); }
    } catch { /* offline: try again later */ }
  }

  // ---------------------------------------------------------------- events
  let qTimer;
  $("#q").addEventListener("input", e => { clearTimeout(qTimer); qTimer = setTimeout(() => { state.q = e.target.value.trim(); renderGrid(); renderNewStrip(); }, 90); });
  $("#sort").addEventListener("change", e => { state.sort = e.target.value; store.set("ct-sort", state.sort); renderGrid(); });
  $("#onlyNew").addEventListener("change", e => { state.onlyNew = e.target.checked; update(); });
  $("#clearBtn").addEventListener("click", clearFilters);
  $("#closeBtn").addEventListener("click", closeDrawer);
  $("#scrim").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") { if ($("#drawer").classList.contains("open")) closeDrawer(); else if (document.activeElement === $("#q")) { $("#q").value = ""; state.q = ""; renderGrid(); } }
    if (e.key === "/" && document.activeElement.tagName !== "INPUT" && document.activeElement.tagName !== "TEXTAREA") { e.preventDefault(); $("#q").focus(); }
  });
  window.addEventListener("hashchange", () => {
    const m = location.hash.match(/^#item=(.+)$/);
    if (m) openItem(decodeURIComponent(m[1]), false); else closeDrawer();
  });

  const savedSort = store.get("ct-sort");
  if (savedSort) { state.sort = savedSort; $("#sort").value = savedSort; }

  load().then(() => {
    const m = location.hash.match(/^#item=(.+)$/);
    if (m) openItem(decodeURIComponent(m[1]), false);
  });
  if (!STATIC) {
    setInterval(poll, 30000);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  }
})();
