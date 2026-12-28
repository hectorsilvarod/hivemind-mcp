# hivemind-mcp

**One shared brain for all your AI assistants, plus an AI War Room where several models debate a question together.**

If you use ChatGPT, Gemini, Claude, and Grok, each one normally only knows what you told *it*. hivemind-mcp gives them one shared memory that every connected AI can read and write over **MCP** (Model Context Protocol, the open standard AI apps use to connect to tools). Every change is saved in Git, so you can see who wrote what and undo anything.

It also includes:

- A **Shared Task Handoff Board**, so your everyday AI apps can collaborate without any API keys: one AI posts a task, the others add their answers, and the final verdict can be saved into the brain.
- An **AI War Room**, which asks several AI models the same question at the same time, has them critique each other's answers anonymously, and writes one final verdict.
- A **local web dashboard** to see and test all of this in your browser. It is plain HTML, CSS, and JavaScript, with no build step.

---

## Quick start

You need Python 3.11+ and Git.

~~~bash
git clone https://github.com/YOUR-USERNAME/hivemind-mcp.git
cd hivemind-mcp
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
hivemind serve --host 127.0.0.1 --port 8765
~~~

Open **http://127.0.0.1:8765/** for the dashboard. The MCP endpoint is **http://127.0.0.1:8765/mcp**.

Your brain is stored outside the project, in ~/.hivemind-mcp/brain by default. Set HIVEMIND_DATA_DIR to put it somewhere else.

### Try it from the command line

~~~bash
hivemind add "Prefers plain-English explanations." --source user --category profile
hivemind add "Launch plan uses a blue logo." --source chatgpt --category "Launch Plan"
hivemind search logo
hivemind history
hivemind undo
hivemind war-room "Should we launch on Friday or Monday?" --demo
~~~

---

## How the shared brain works

Memories are plain Markdown files you can open and read yourself:

| File | What goes there |
| --- | --- |
| profile.md | Stable facts and preferences |
| decisions.md | Decisions, including War Room verdicts and resolved handoff tasks |
| notes.md | Everything else |
| projects/<name>.md | One file per project |
| tasks.json | The shared task handoff board |
| war_room/<session>.json | Saved War Room debates |

Each memory is one line with an ID, a UTC timestamp, the source (chatgpt, gemini, grok, claude, user, or war-room), and a category:

~~~markdown
- [hm-1a2b3c4d] Prefers plain-English explanations. <!-- src:user ts:2026-01-01T12:00:00Z cat:profile -->
~~~

Memories are capped at 1,000 characters so AIs get short, clean facts instead of giant dumps.

Every add, edit, delete, task change, and saved debate becomes a Git commit such as [chatgpt] add hm-1a2b3c4d to profile. hivemind undo reverts the most recent change with a new commit, so nothing is ever lost from history. You can also undo one specific commit.

---

## MCP tools

| Tool | What it does |
| --- | --- |
| brain_read | Read memories, optionally for one category or project |
| brain_search | Keyword search with source, category, or project filters |
| brain_add | Save a concise memory (tagged with the source AI) |
| brain_update | Edit a memory by ID |
| brain_remove | Delete a memory by ID (undoable) |
| brain_history | Show the Git audit log |
| brain_undo | Revert the last change or a specific commit |
| task_create | Post a task to the handoff board |
| task_list | List tasks and their contributions |
| task_contribute | Add an AI's answer to an open task |
| task_resolve | Close a task with a verdict (saved to decisions.md by default) |
| war_room_run | Run the 3-stage multi-model debate |
| war_room_list | List past debates or fetch one by session_id |

The server speaks MCP JSON-RPC 2.0 over **Streamable HTTP** at /mcp (initialize, tools/list, tools/call, ping).

---

## Connecting your AI apps

Cloud AI apps connect to MCP servers **from their own servers**, not from your computer. That means:

1. The server needs a **public HTTPS address**. For local testing, expose it with a tunnel, for example ngrok http 8765 or cloudflared tunnel --url http://localhost:8765.
2. Before exposing it, **set a token** so strangers cannot read or change your brain:

~~~bash
export HIVEMIND_API_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
hivemind serve --host 127.0.0.1 --port 8765
~~~

Clients can send the token as Authorization: Bearer <token> or X-API-Key: <token>. Apps that only let you paste a URL can use https://your-tunnel-address/mcp/<token> instead.

Without a token, the server only answers requests coming from the same computer, and hivemind serve refuses to listen on a non-local address.

Tip: ask each AI to "use the hivemind brain; check it at the start of a chat and save lasting facts with brain_add, setting source to your name."

### ChatGPT

1. On the ChatGPT website, open **Settings → Plugins**.
2. Choose **+ → Add custom MCP server**.
3. Name it Hivemind and paste your public MCP URL.
4. Choose the authentication option that fits (a token in the URL works for apps that cannot set headers), confirm, and create it.
5. In a new chat, type @ and pick Hivemind.

Note: OpenAI currently lists custom MCP servers for Business, Enterprise, and Edu workspaces, on the web only.

### Gemini

1. On a computer, open **gemini.google.com → Settings → Connected Apps**.
2. Under **Custom apps**, choose **Add a custom app** and paste your public MCP URL.
3. Gemini custom apps are available to eligible personal accounts and expect OAuth sign-in. If your setup uses a token instead, use the Gemini CLI:

~~~bash
gemini mcp add --transport http --header "Authorization: Bearer YOUR_TOKEN" hivemind https://your-public-address/mcp
~~~

### Claude

1. Open **Settings → Connectors → Add custom connector**.
2. Paste your public MCP URL. It must be HTTPS on the standard port 443.
3. If you set a token, choose API key sign-in and send it as Authorization: Bearer.

Claude reaches remote connectors from Anthropic's cloud, so localhost will not work.

### Grok

1. Open **grok.com/connectors**.
2. Choose **New Connector → Custom**.
3. Paste your public HTTPS MCP URL and complete any authentication.

If you use Grok Bot or another MCP-capable assistant, add the same remote MCP URL as a custom connector.

Menus in AI apps change often. If a step looks different, look for "custom connector", "custom app", or "MCP server" in that app's settings.

---

## AI War Room

The War Room runs three stages:

1. **Independent answers.** Relevant brain memories are pulled in, then every selected model answers the question in parallel.
2. **Anonymous cross-critique.** Each model reviews the answers labeled only "Answer A", "Answer B", and so on, points out blind spots and disagreements, and ranks them.
3. **Synthesis.** A chair model writes the final verdict, an agreement score, key disagreements, and next steps. Optionally the verdict is saved into decisions.md.

If one model fails, the debate continues with the others. If the synthesis step fails, the top-ranked answer is shown instead.

### Choosing how it runs

| Mode | How to enable | Notes |
| --- | --- | --- |
| Demo Mode | --demo, mode="demo", or no keys set | Offline simulation with pretend panelists. Clearly labeled **Demo Mode**. Free, no keys needed. |
| OpenRouter | Set OPENROUTER_API_KEY | One key reaches GPT, Gemini, Grok, and Claude models. Change the lineup with HIVEMIND_OPENROUTER_MODELS or the models option. |
| Direct keys | Set any of OPENAI_API_KEY, GEMINI_API_KEY, XAI_API_KEY, ANTHROPIC_API_KEY | Whichever keys are present are used automatically. |

With mode auto (the default), OpenRouter is used if its key exists, otherwise direct keys, otherwise Demo Mode. Live runs call paid APIs and may cost money.

~~~bash
hivemind war-room "Which database should a small side project use?" --demo
hivemind war-room "Which database should a small side project use?" --mode openrouter --save
~~~

---

## Dashboard

The dashboard at / has four tabs:

- **Shared Brain**: memories, search, source filters, one-click undo, and a Git history viewer.
- **AI War Room**: ask a question, pick a mode and models, and see all three stages side by side, with a "Saved to brain" badge.
- **Handoff Board**: shared tasks, contributions from each AI, and resolving with an optional save to the brain.
- **Connect AIs**: your live MCP URL and setup steps for each AI app.

If HIVEMIND_API_TOKEN is set, the dashboard asks for it once and keeps it in your browser only.

## REST API

The dashboard uses a small JSON API: GET /api/status, GET/POST /api/brain, GET /api/brain/search, DELETE /api/brain/{id}, GET /api/brain/history, POST /api/brain/undo, GET/POST /api/tasks, POST /api/tasks/{id}/contribute, POST /api/tasks/{id}/resolve, GET/POST /api/war-room, and GET /api/war-room/{session_id}. GET /api/health is public.

---

## Security and privacy

- Keep your brain folder private. It holds whatever you and your AIs save.
- Always set HIVEMIND_API_TOKEN before exposing the server through a tunnel.
- API keys are read from environment variables only. Copy .env.example to .env for your own values and never commit .env.
- python scripts/privacy_scan.py checks tracked files for secrets and personal details.

## Development

~~~bash
pip install -e ".[dev]"
pytest
python scripts/privacy_scan.py
~~~

## License

MIT. See LICENSE.
