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

Use Authorization: Bearer or X-API-Key for clients with custom headers. Legacy token URLs can expose credentials in logs and history. Avoid them. Never forward a tokenless listener through a proxy or tunnel. The proxy can look like a local client.

### Optional OAuth 2.1 for web connectors

Follow the [Auth0, proxy and client setup guide](docs/oauth-setup.md).

Hivemind serves one private brain. It acts as a protected resource and delegates sign-in, consent, registration, authorization codes and refresh tokens to an external authorization server. Install with `pip install -e ".[oauth]"`. Export all four variables below, alongside the separate dashboard token above. The application reads the process environment. It does not automatically load .env.

| Variable | Required value |
| --- | --- |
| HIVEMIND_OAUTH_RESOURCE | Public HTTPS URL ending in /mcp at the domain root, e.g. https://brain.example/mcp |
| HIVEMIND_OAUTH_ISSUER | Exact HTTPS issuer in the provider metadata |
| HIVEMIND_OAUTH_JWKS | Trusted HTTPS signing key endpoint for that issuer |
| HIVEMIND_OAUTH_SUBJECT | Exact permitted account subject (sub), stored privately |

Configure the issuer for authorization code with PKCE S256, RFC 8414 discovery, resource indicators, exact callback URLs and an API-specific scope named `hivemind`. Issue short-lived RS256 JWT access tokens with exp, iss, sub and the exact resource URL as aud. Scope can be a space-delimited string or list in scope or scp. Use kid during key rotation. ES256 and a maximum token lifetime are opt-in. Grant access only to the owner. OAuth replaces static MCP credentials while REST still requires the separate API token.

Preserve Host, HTTPS scheme and Authorization at the trusted reverse proxy. Publish /mcp and both /.well-known/oauth-protected-resource and /.well-known/oauth-protected-resource/mcp. Keep REST and dashboard routes private where possible. Check that a request without credentials gets a 401 Bearer challenge and the metadata points at the intended issuer. An unsupported GET stream returns 405 after authentication. Use POST with application/json and Accept: application/json, text/event-stream. This stateless server responds with JSON, accepts notifications with 202 and negotiates up to 2025-11-25. No session ID or persistent stream is needed.

| Client | Connection checklist |
| --- | --- |
| [ChatGPT](https://developers.openai.com/plugins/build/auth) | Add the remote MCP server under Plugins or Apps where enabled. Choose OAuth and an issuer supporting ChatGPT client metadata (CIMD) or dynamic registration (DCR). |
| [Claude](https://support.claude.com/en/articles/11175166) | Use Settings → Connectors → Add custom connector, OAuth, and the matching CIMD, DCR or pre-registered client option. |
| [Gemini web](https://developers.google.com/connected-apps/mcp/oauth) | Use Connected Apps → Add a custom app on an eligible account. For automatic OAuth setup, the issuer must advertise a working registration_endpoint. CIMD alone is insufficient. Use the Google callback URLs assigned to the integration. |

For each hosted client, sign in, list tools, read a synthetic test memory and confirm a permitted write in a disposable brain. Repeat after token expiry and verify revoked access is denied after the access token expires. Local SDK tests do not certify account eligibility, hosted callbacks or provider availability. Live debates can outlast a client timeout. Check session history before resubmitting a paid run.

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

### Retrying a debate

Use one unique Idempotency-Key header on REST or idempotency_key in the POST body or war_room_run arguments. Reuse it only for retries with identical inputs. Use 1–128 letters, digits, periods, underscores, colons or hyphens. The single server process shares concurrent requests and remembers completed sessions for ten minutes, up to 128 keys. A restart or separate worker loses this protection. Check history before retrying across restarts. A new intentional run needs a new key.

Provider calls retry HTTP 429 and 5xx up to twice with 250 and 500 ms backoff. Longer Retry-After values take precedence up to five seconds. Longer waits stop retries. Timeouts and other HTTP failures are not retried automatically. An upstream failure can occur after billing.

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

Simple is the default. Switch to Advanced for filters, history, detailed debates, model selection and connector instructions. This preference stays in the browser. Both views use the same brain and four tabs.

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
- python scripts/privacy_scan.py checks staged files for secrets and personal details. Keep names outside the repository in a private text file and set HIVEMIND_DENY_FILE to its path, or use --deny-file.

## Development

~~~bash
pip install -e ".[dev,browser]"
playwright install chromium
pytest
python scripts/privacy_scan.py
~~~

For an installed Google Chrome, use BROWSER_CHANNEL=chrome instead of downloading Chromium. The browser test skips when Playwright is absent. Set DASHBOARD_SHOTS to a directory outside the repo to capture synthetic test screenshots.

## License

MIT. See LICENSE.
