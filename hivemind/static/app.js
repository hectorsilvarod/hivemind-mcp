(() => {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const TOKEN_KEY = "hivemind_token";
  let sourceFilter = "";
  let taskFilter = "all";

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function toast(msg, isError = false) {
    const t = $("#toast");
    t.textContent = msg;
    t.classList.toggle("error", isError);
    t.classList.remove("hidden");
    clearTimeout(toast._h);
    toast._h = setTimeout(() => t.classList.add("hidden"), 3200);
  }

  let promptPending;
  function askToken() {
    if (promptPending) return promptPending;
    promptPending = new Promise((resolve) => {
      const dlg = $("#token-dialog");
      dlg.returnValue = "";
      dlg.showModal();
      dlg.addEventListener("close", () => {
        const v = dlg.returnValue === "ok" ? $("#token-input").value.trim() : "";
        $("#token-input").value = "";
        promptPending = null;
        if (v) localStorage.setItem(TOKEN_KEY, v);
        resolve(v);
      }, { once: true });
    });
    return promptPending;
  }

  async function api(path, options = {}, retried = false) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    const token = localStorage.getItem(TOKEN_KEY);
    if (token) headers["Authorization"] = "Bearer " + token;
    const res = await fetch(path, Object.assign({}, options, { headers }));
    if (res.status === 401 && !retried) {
      if (token === localStorage.getItem(TOKEN_KEY)) {
        localStorage.removeItem(TOKEN_KEY);
        if (!await askToken()) throw new Error("Access token required");
      }
      return api(path, options, true);
    }
    let data = null;
    try { data = await res.json(); } catch (_) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || ("HTTP " + res.status));
    return data;
  }

  const fmtTime = (ts) => {
    if (!ts) return "";
    const d = new Date(ts);
    return isNaN(d) ? ts : d.toLocaleString();
  };
  const srcTag = (s) => '<span class="tag ' + esc(s) + '">' + esc(s) + "</span>";

  const viewKey = "hivemind_view";
  const advanced = () => document.body.dataset.view === "advanced";
  function setView(view) {
    document.body.dataset.view = view === "advanced" ? "advanced" : "simple";
    $$(".switch button").forEach((btn) => {
      btn.setAttribute("aria-pressed", btn.dataset.view === document.body.dataset.view);
    });
    if (!advanced() && sourceFilter) $('#source-chips [data-source=""]').click();
  }
  $$(".switch button").forEach((btn) => btn.addEventListener("click", () => {
    setView(btn.dataset.view);
    localStorage.setItem(viewKey, document.body.dataset.view);
  }));
  setView(localStorage.getItem(viewKey));

  // ---------------- tabs
  $(".tab.active").setAttribute("aria-current", "page");
  $$(".tab").forEach((btn) => btn.addEventListener("click", () => {
    $("#toast").classList.add("hidden");
    $$(".tab").forEach((b) => {
      b.classList.toggle("active", b === btn);
      b.setAttribute("aria-current", b === btn ? "page" : "false");
    });
    $$(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + btn.dataset.tab));
    if (btn.dataset.tab === "brain") loadBrain();
    if (btn.dataset.tab === "war") loadWarHistory();
    if (btn.dataset.tab === "tasks") loadTasks();
    if (btn.dataset.tab === "connect") loadStatus();
  }));

  // ---------------- status

  async function loadStatus() {
    try {
      const s = await api("/api/status");
      const wr = s.war_room || {};
      $("#status-pills").innerHTML =
        '<span class="pill">memories <b>' + esc(s.brain.entries) + "</b></span>" +
        '<span class="pill">commits <b>' + esc(s.brain.commits) + "</b></span>" +
        '<span class="pill">open tasks <b>' + esc(s.tasks.open) + "</b></span>" +
        '<span class="pill">war room <b>' + esc(wr.default_mode === "demo" ? "Demo Mode" : wr.default_mode) + "</b></span>";
      $("#war-availability").textContent =
        "Available: " + (wr.openrouter ? "OpenRouter, " : "") +
        ((wr.direct || []).length ? "direct keys (" + wr.direct.join(", ") + "), " : "") +
        "Demo Mode. Default: " + wr.default_mode + ".";
      renderConnect(s);
    } catch (e) { toast(e.message, true); }
  }

  // ---------------- brain
  async function loadBrain() {
    const q = $("#search-q").value.trim();
    try {
      let entries;
      if (q) {
        const params = new URLSearchParams({ q, limit: "100" });
        if (sourceFilter) params.set("source", sourceFilter);
        entries = (await api("/api/brain/search?" + params)).results;
      } else {
        const params = new URLSearchParams();
        if (sourceFilter) params.set("source", sourceFilter);
        entries = (await api("/api/brain?" + params)).entries;
      }
      $("#brain-count").textContent = "(" + entries.length + ")";
      $("#brain-list").innerHTML = entries.length ? entries.map((e) =>
        '<div class="item"><div class="meta">' + srcTag(e.source) +
        '<span class="tag">' + esc(e.category) + "</span><span>" + esc(e.id) + "</span><span>" + esc(fmtTime(e.timestamp)) + "</span>" +
        '<span class="spacer"></span><button class="btn small danger" data-del="' + esc(e.id) + '">Delete</button></div>' +
        '<div class="text">' + esc(e.text) + "</div></div>").join("") : '<div class="empty">' + (q || sourceFilter ? "No matches. Try another search or source." : "Your saved memories will appear here.") + '</div>';
    } catch (e) { toast(e.message, true); }
  }

  $("#brain-list").addEventListener("click", async (ev) => {
    const id = ev.target.dataset && ev.target.dataset.del;
    if (!id) return;
    try { await api("/api/brain/" + encodeURIComponent(id), { method: "DELETE" }); toast("Deleted " + id + " (undo available)"); loadBrain(); loadStatus(); }
    catch (e) { toast(e.message, true); }
  });

  $("#add-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const r = await api("/api/brain", { method: "POST", body: JSON.stringify({
        text: $("#add-text").value, source: advanced() ? $("#add-source").value : "user",
        category: advanced() ? $("#add-category").value || "notes" : "notes" }) });
      $("#add-text").value = "";
      toast("Saved " + r.entry.id + " · commit " + r.commit);
      loadBrain(); loadStatus();
    } catch (e) { toast(e.message, true); }
  });

  let searchTimer;
  $("#search-q").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(loadBrain, 200); });
  $("#source-chips").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    sourceFilter = chip.dataset.source;
    $$("#source-chips .chip").forEach((c) => c.classList.toggle("active", c === chip));
    loadBrain();
  });

  $("#undo-btn").addEventListener("click", async () => {
    try {
      const r = await api("/api/brain/undo", { method: "POST", body: "{}" });
      toast("Undid: " + r.undone_message);
      loadBrain(); loadStatus();
      if (!$("#history-card").classList.contains("hidden")) loadHistory();
    } catch (e) { toast(e.message, true); }
  });

  async function loadHistory() {
    try {
      const h = (await api("/api/brain/history?limit=100")).history;
      $("#history-list").innerHTML = h.map((c) =>
        '<div class="item"><div class="meta"><code>' + esc(c.commit) + "</code>" + (c.source ? srcTag(c.source) : "") +
        "<span>" + esc(fmtTime(c.timestamp)) + "</span>" +
        (c.is_undo ? '<span class="tag">undo</span>' : "") + (c.undone ? '<span class="tag bad">undone</span>' : "") +
        '<span class="spacer"></span>' +
        (!c.is_undo && !c.message.startsWith("init ") ? '<button class="btn small" data-revert="' + esc(c.commit) + '">Undo this</button>' : "") +
        '</div><div class="text">' + esc(c.message) + "</div></div>").join("");
    } catch (e) { toast(e.message, true); }
  }
  $("#history-btn").addEventListener("click", () => { $("#history-card").classList.remove("hidden"); loadHistory(); });
  $("#history-close").addEventListener("click", () => $("#history-card").classList.add("hidden"));
  $("#history-list").addEventListener("click", async (ev) => {
    const c = ev.target.dataset && ev.target.dataset.revert;
    if (!c) return;
    try { const r = await api("/api/brain/undo", { method: "POST", body: JSON.stringify({ commit: c }) }); toast("Undid: " + r.undone_message); loadHistory(); loadBrain(); loadStatus(); }
    catch (e) { toast(e.message, true); }
  });

  // ---------------- war room
  function renderWar(s) {
    const st3 = s.stage3_synthesis || {};
    const demoBadge = s.demo ? '<span class="tag demo">DEMO MODE</span>' : '<span class="tag ok">' + esc(s.mode_label) + "</span>";
    let html = '<div class="card"><div class="card-head"><h2>Debate ' + esc(s.session_id) + "</h2><div>" + demoBadge +
      ' <span class="tag ' + (s.status === "completed" ? "ok" : "bad") + '">' + esc(s.status) + "</span></div></div>" +
      '<p><b>Question:</b> ' + esc(s.question) + "</p>" + (s.note ? '<p class="muted">' + esc(s.note) + "</p>" : "") +
      (s.error ? '<p class="muted">' + esc(s.error) + "</p>" : "");

    html += '<div class="' + (s.stage3_synthesis ? "advanced" : "") + '">';
    html += '<div class="stage"><h3 class="stage-title"><span class="stage-num">0</span> Shared Brain context (' + (s.brain_context || []).length + ")</h3>";
    html += (s.brain_context || []).length ? '<div class="list">' + s.brain_context.map((c) =>
      '<div class="item"><div class="meta">' + srcTag(c.source) + '<span class="tag">' + esc(c.category) + "</span></div>" + esc(c.text) + "</div>").join("") + "</div>"
      : '<div class="empty">No brain context yet.</div>';
    html += "</div>";

    html += '<div class="stage"><h3 class="stage-title"><span class="stage-num">1</span> Independent answers (parallel)</h3><div class="grid-3">' +
      (s.stage1_answers || []).map((a) => '<div class="item answer"><div class="meta">' +
        (a.label ? '<span class="tag">' + esc(a.label) + "</span>" : "") + "<b>" + esc(a.model) + "</b>" +
        '<span class="tag ' + (a.ok ? "ok" : "bad") + '">' + (a.ok ? "ok" : "failed") + "</span><span>" + esc(a.latency_ms) + " ms</span></div>" +
        '<div class="text">' + esc(a.ok ? a.answer : a.error) + "</div></div>").join("") + "</div></div>";

    html += '<div class="stage"><h3 class="stage-title"><span class="stage-num">2</span> Anonymous cross-critique</h3><div class="grid-3">' +
      ((s.stage2_critiques || []).length ? s.stage2_critiques.map((c) => '<div class="item critique"><div class="meta"><b>' + esc(c.critic) + "</b>" +
        '<span class="tag ' + (c.ok ? "ok" : "bad") + '">' + (c.ok ? "ok" : "failed") + "</span></div>" +
        '<div class="text">' + esc(c.ok ? c.critique : c.error) + "</div>" +
        (c.ranking && c.ranking.length ? '<p class="muted">Ranking: ' + esc(c.ranking.join(" > ")) + "</p>" : "") + "</div>").join("")
        : '<div class="empty">No critiques.</div>') + "</div></div>";

    html += "</div>";
    if (s.stage3_synthesis) {
      const pct = Math.round((st3.agreement_score || 0) * 100);
      html += '<div class="stage"><h3 class="stage-title"><span class="stage-num advanced">3</span> Final verdict</h3><div class="verdict">' +
        '<div class="meta row" style="align-items:center"><span class="muted">Chair: ' + esc(st3.chair) + "</span>" +
        (st3.saved_to_brain ? '<span class="tag ok">✓ Saved to brain · ' + esc(st3.saved_to_brain) + "</span>" : '<span class="tag">not saved</span>') +
        (s.demo ? '<span class="tag demo">Demo Mode output</span>' : "") + "</div>" +
        '<div class="text">' + esc(st3.verdict) + "</div>" +
        '<p class="muted">Agreement score: ' + pct + '%</p><div class="meter"><div style="width:' + pct + '%"></div></div>' +
        ((st3.key_disagreements || []).length ? "<h3 style='margin-top:12px'>Key disagreements</h3><ul>" + st3.key_disagreements.map((d) => "<li>" + esc(d) + "</li>").join("") + "</ul>" : "") +
        ((st3.next_steps || []).length ? "<h3>Next steps</h3><ul>" + st3.next_steps.map((d) => "<li>" + esc(d) + "</li>").join("") + "</ul>" : "") +
        ((st3.ranking || []).length ? '<p class="muted">Peer ranking: ' + st3.ranking.map((r) => esc(r.label) + " (" + esc(r.model) + ")").join(" > ") + "</p>" : "") +
        "</div></div>";
    }
    html += "</div>";
    $("#war-result").innerHTML = html;
    $("#war-result").scrollIntoView({ block: "start" });
  }

  $("#war-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const btn = $("#war-run");
    if (btn.disabled) return;
    btn.disabled = true; btn.textContent = "Deliberating…";
    try {
      const models = $("#war-models").value.split(",").map((m) => m.trim()).filter(Boolean);
      const s = await api("/api/war-room", { method: "POST", body: JSON.stringify({
        idempotency_key: crypto.randomUUID?.(), question: $("#war-question").value, mode: $("#war-mode").value, models: advanced() ? models : [], save_to_brain: $("#war-save").checked }) });
      renderWar(s);
      loadWarHistory(); loadStatus();
    } catch (e) { toast(e.message, true); }
    finally { btn.disabled = false; btn.textContent = "Run War Room"; }
  });

  async function loadWarHistory() {
    try {
      const r = await api("/api/war-room?limit=20");
      $("#war-history").innerHTML = r.sessions.length ? r.sessions.map((s) =>
        '<div class="item"><div class="meta"><code>' + esc(s.session_id) + "</code>" +
        (s.demo ? '<span class="tag demo">demo</span>' : '<span class="tag">' + esc(s.mode) + "</span>") +
        "<span>" + esc(fmtTime(s.started_at)) + "</span>" + (s.saved_to_brain ? '<span class="tag ok">saved</span>' : "") +
        '<span class="spacer"></span><button class="btn small" data-session="' + esc(s.session_id) + '">Open</button></div>' +
        '<div class="text"><b>' + esc(s.question) + "</b></div></div>").join("") : '<div class="empty">No debates yet.</div>';
    } catch (e) { toast(e.message, true); }
  }
  $("#war-history").addEventListener("click", async (ev) => {
    const id = ev.target.dataset && ev.target.dataset.session;
    if (!id) return;
    try { renderWar(await api("/api/war-room/" + encodeURIComponent(id))); }
    catch (e) { toast(e.message, true); }
  });

  // ---------------- tasks
  async function loadTasks() {
    try {
      const r = await api("/api/tasks?status=" + encodeURIComponent(taskFilter));
      $("#task-list").innerHTML = r.tasks.length ? r.tasks.map((t) => {
        const open = t.status === "open";
        return '<div class="card"><div class="card-head"><h2>' + esc(t.title) + '</h2><span class="tag ' + (open ? "ok" : "") + '">' + esc(t.status) + "</span></div>" +
          '<div class="meta muted"><code>' + esc(t.id) + "</code> · created by " + srcTag(t.created_by) + " · " + esc(fmtTime(t.created_at)) + "</div>" +
          '<p>' + esc(t.prompt) + "</p>" +
          (t.contributions || []).map((c) => '<div class="item contrib"><div class="meta">' + srcTag(c.agent) + "<span>" + esc(fmtTime(c.timestamp)) + "</span></div><div class='text'>" + esc(c.response) + "</div></div>").join("") +
          (t.verdict ? '<div class="verdict" style="margin-top:10px"><div class="meta">Verdict by ' + srcTag(t.resolved_by) +
            (t.saved_entry_id ? '<span class="tag ok">✓ Saved to brain · ' + esc(t.saved_entry_id) + "</span>" : "") + '</div><div class="text">' + esc(t.verdict) + "</div></div>" : "") +
          (open ? '<div class="grid-2" style="margin-top:12px"><form class="stack contrib-form" data-id="' + esc(t.id) + '"><div class="row"><select name="agent"><option>chatgpt</option><option>gemini</option><option>grok</option><option>claude</option><option>user</option></select>' +
            '<input name="response" class="grow" placeholder="Add a contribution…" required><button class="btn" type="submit">Contribute</button></div></form>' +
            '<form class="stack resolve-form" data-id="' + esc(t.id) + '"><div class="row"><input name="verdict" class="grow" placeholder="Final verdict…" required>' +
            '<label class="check"><input type="checkbox" name="save" checked> Save to brain</label><button class="btn primary" type="submit">Resolve</button></div></form></div>' : "") +
          "</div>";
      }).join("") : '<div class="empty">No tasks here yet.</div>';
    } catch (e) { toast(e.message, true); }
  }
  $("#task-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      await api("/api/tasks", { method: "POST", body: JSON.stringify({ title: $("#task-title").value, prompt: $("#task-prompt").value, created_by: advanced() ? $("#task-by").value : "user" }) });
      $("#task-title").value = ""; $("#task-prompt").value = "";
      toast("Task created"); loadTasks(); loadStatus();
    } catch (e) { toast(e.message, true); }
  });
  $("#task-filter").addEventListener("click", (ev) => {
    const chip = ev.target.closest(".chip");
    if (!chip) return;
    taskFilter = chip.dataset.status;
    $$("#task-filter .chip").forEach((c) => c.classList.toggle("active", c === chip));
    loadTasks();
  });
  $("#task-list").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const id = encodeURIComponent(f.dataset.id);
    try {
      if (f.classList.contains("contrib-form")) {
        await api("/api/tasks/" + id + "/contribute", { method: "POST", body: JSON.stringify({ agent: f.agent.value, response: f.response.value }) });
        toast("Contribution added");
      } else if (f.classList.contains("resolve-form")) {
        const r = await api("/api/tasks/" + id + "/resolve", { method: "POST", body: JSON.stringify({ verdict: f.verdict.value, save_to_brain: f.save.checked, resolved_by: "user" }) });
        toast(r.saved_to_brain ? "Resolved and saved to brain" : "Resolved");
      }
      loadTasks(); loadStatus(); loadBrain();
    } catch (e) { toast(e.message, true); }
  });

  // ---------------- connect
  function renderConnect(s) {
    const url = s.oauth_resource || location.origin + "/mcp";
    $("#mcp-url").textContent = url;
    $("#auth-note").textContent = s.oauth_resource
      ? "OAuth enabled for MCP. Sign in with the configured provider. The dashboard uses its own access token."
      : s.auth_required
        ? "For clients with custom headers, send Authorization: Bearer <token>. For web connectors, configure OAuth."
        : "Local development only. Configure authentication before using a public HTTPS endpoint.";
    const cards = [
      ["ChatGPT", ["On the web, open Settings → Plugins.", "Choose + → Add custom MCP server.", "Name it Hivemind and paste the MCP URL (public HTTPS).", "Pick the authentication the server uses, confirm, then Create.", "In a new chat type @ and select Hivemind. Availability depends on your account and workspace settings."]],
      ["Gemini", ["On a computer, open gemini.google.com → Settings → Connected Apps.", "Under Custom apps choose Add a custom app and paste the MCP URL.", "For OAuth, use an issuer with dynamic client registration. For header tokens use Gemini CLI.", "Gemini CLI: gemini mcp add --transport http hivemind <MCP URL>."]],
      ["Claude", ["Open Settings → Connectors → Add custom connector.", "Paste the MCP URL (public HTTPS on port 443).", "Select OAuth for a protected connector and authorize access.", "Claude Desktop can also run local stdio servers, but remote connectors are reached from Anthropic's cloud."]],
      ["Grok", ["Open grok.com/connectors.", "Choose New Connector → Custom.", "Paste the public HTTPS MCP URL and finish any authentication.", "Grok Bot: add the same remote MCP URL as a custom connector if your workspace allows it."]],
    ];
    $("#connect-cards").innerHTML = cards.map(([name, steps]) =>
      '<div class="card"><h2>' + esc(name) + '</h2><ol class="steps">' + steps.map((x) => "<li>" + esc(x) + "</li>").join("") + "</ol></div>").join("");
  }

  document.addEventListener("click", async (ev) => {
    const id = ev.target.dataset && ev.target.dataset.copy;
    if (!id) return;
    try { await navigator.clipboard.writeText($("#" + id).textContent); toast("Copied"); } catch (_) { toast("Copy failed", true); }
  });

  loadStatus();
  loadBrain();
})();
