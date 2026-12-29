# Connect one private Hivemind brain through Auth0

Use a disposable brain and a dedicated Auth0 tenant for the first connection. The single owner can read and change all memories and use paid tools. Keep credentials, account identifiers, real hostnames and deny terms in an external secret manager or private environment. Never paste tokens into URLs or commit a populated configuration file.

## 1. Choose the public address and proxy

1. Pick a stable HTTPS origin. The example resource is `https://brain.example/mcp`. Use the same URL, with no final slash, for the API identifier, token audience and every connector.
2. Bind Hivemind to loopback and set a long random `HIVEMIND_API_TOKEN` for the dashboard and REST. For Cloudflare Tunnel route the public hostname to `http://127.0.0.1:8765`. For Tailscale Funnel use `tailscale funnel 8765` and use its actual public HTTPS hostname. Start `tailscaled` with a state directory, for example `tailscaled --statedir=/var/lib/tailscale` (use a folder you own if it runs without root). Without `--statedir`, Funnel can fail with a TLS error mentioning "no TailscaleVarRoot". Start with authentication configured before making anything public.
3. By default, set `HIVEMIND_ALLOWED_ORIGINS` to the exact public origin, e.g. `https://brain.example`, without /mcp. Separate multiple origins with commas. This list replaces inferred origins. Add the local browser origin if needed. This is an Origin check, not cross-origin browser access or authentication. Prefer this explicit list and leave `HIVEMIND_TRUSTED_PROXIES` empty for Cloudflare Tunnel and Tailscale Funnel.
4. Only if the proxy explicitly overwrites inbound `X-Forwarded-Host` and `X-Forwarded-Proto` headers, leave the list empty and set `HIVEMIND_TRUSTED_PROXIES` to the immediate proxy IPs or CIDRs, e.g. `127.0.0.1/32,::1/128` for a dedicated local proxy. Preserve Host or set X-Forwarded-Host, and set X-Forwarded-Proto to https. Never trust a client-provided chain. Use the explicit list if the tunnel rewrites Host or omits the scheme. Keep Uvicorn proxy header processing disabled so Hivemind sees the real peer. Both settings require a dashboard token.
5. Preserve Authorization. Expose /mcp and both protected-resource metadata paths below without an interactive proxy login. Restrict dashboard and REST routes separately where possible.

## 2. Set up Auth0

1. In Auth0 Dashboard → Applications → APIs → Create API, name it Hivemind, use the resource URL as Identifier and RS256 for signing. In Permissions, add the permission `hivemind` for access to the shared brain. Set a short access token lifetime, e.g. 900 seconds. Turn **Allow Offline Access** ON. Access tokens this short expire after 900 seconds, and without refresh tokens the AI apps cannot renew quietly, so they ask you to sign in again about every 15 minutes. With it on, clients that request the `offline_access` scope receive refresh tokens. After changing this setting, disconnect and reconnect each client once.
2. Configure **Default Third-Party User-Delegated Permissions** for dynamically registered clients. Under the API's Settings → **Default Permissions for Third Party Apps**, select **Authorized** for **User-Delegated Access**, select only `hivemind`, and save. These default permissions apply automatically to newly registered clients; do not create individual grants for each client. Leave Client Access (machine access) unauthorized. Keep user consent enabled.
3. In Authentication → Database select a dedicated connection. Disable public signups and enable Promote Connection to Domain Level. Under User Management → Users create the intended owner in that connection. Copy that user's ID privately as the subject. Domain-level connections are available to third-party apps, so avoid promoting an unrelated connection.
4. In tenant Settings → Advanced enable Resource Parameter Compatibility Profile to map the MCP resource parameter to the API audience. Also enable **Include Issuer in Authorization Responses** so authorization responses include the `iss` parameter, which lets clients verify which authorization server responded (RFC 9207). Save the tenant settings. Enable Dynamic Client Registration (DCR) only after configuring permissions. This allows anyone to register clients. Restrict who can sign in and review the requesting app and exact redirect URI at consent. Never add wildcard callbacks.
5. Inspect the tenant's `/.well-known/openid-configuration`. Confirm the issuer, jwks_uri, authorization_endpoint, token_endpoint, registration_endpoint and S256 in code_challenge_methods_supported. Use authorization code with PKCE S256. The connector generates the verifier, sends its S256 challenge and exchanges the code with the original verifier. If S256 or registration is missing, resolve the tenant configuration before connecting.
6. Export these variables in the private service environment and restart with `hivemind serve` after installing `pip install -e ".[oauth]"`.

| Variable | Value |
| --- | --- |
| HIVEMIND_OAUTH_RESOURCE | Exact API identifier from step 1 |
| HIVEMIND_OAUTH_ISSUER | Discovery issuer, with or without its final slash |
| HIVEMIND_OAUTH_JWKS | HTTPS jwks_uri from the same trusted tenant |
| HIVEMIND_OAUTH_SUBJECT | Owner's exact sub from step 3 |
| HIVEMIND_OAUTH_MAX_LIFETIME | Optional positive seconds, e.g. 900. Requires integer iat and exp and limits exp minus iat. |
| HIVEMIND_OAUTH_ALLOW_ES256 | Leave unset for Auth0 RS256. Set true only for an issuer using ES256 with a matching P-256 key. |

Use a signed access token for this API. ID tokens are inappropriate. The access token must carry `hivemind` in its `scope` claim (or in `scp` when `scope` is absent or null). Having `hivemind` only in the `permissions` claim is not sufficient and returns 403. Make sure the connector requests the `hivemind` scope. Tokens without kid require exactly one signing key in the key set.

[Auth0 DCR](https://auth0.com/docs/get-started/applications/dynamic-client-registration) · [Third-party configuration](https://auth0.com/docs/get-started/applications/third-party-applications/configure-third-party-applications) · [Resource parameter mapping](https://support.auth0.com/center/s/article/mcp-audience-error-with-auth0)

## 3. Check discovery

Run with the real public origin in place of the example. Expect a Bearer 401 challenge and then two JSON documents identifying the same resource and authorization server.

~~~sh
curl -i https://brain.example/mcp
curl -fsS https://brain.example/.well-known/oauth-protected-resource/mcp
curl -fsS https://brain.example/.well-known/oauth-protected-resource
~~~

## 4. Connect each client

- **[Claude](https://support.claude.com/en/articles/11175166)** — On the personal Connectors page choose + Add → Add custom connector. Paste the full resource URL → Continue. Check the name, choose OAuth → Automatic registration (DCR) → Add. Click Connect and authorize the owner. Organization admins use Connectors → Add → Custom → Web before members connect.
- **[ChatGPT](https://help.openai.com/en/articles/12584461)** — On web with permission to create MCP plugins, open Plugins → + → Add custom MCP server. Enter Hivemind and the HTTPS resource under Connection. Choose OAuth and dynamic registration if prompted. Read and acknowledge the risk warning → Create as a plugin. Sign in, review the discovered tools and select the plugin in a new chat. Legacy workspaces may use Settings → Apps → Create.
- **[Gemini](https://support.google.com/gemini/answer/17209137)** — On an eligible personal account open Gemini web → Settings → Connected Apps (sometimes under Personal Intelligence). Under Custom apps choose Add a custom app or the first-app link field. Paste the full MCP URL, leave manual credentials blank for DCR, click Next and complete consent. Type @ and select Hivemind. See [Google OAuth requirements](https://developers.google.com/connected-apps/mcp/oauth).

Other notes from live testing:

- **Grok Bot:** add the full resource URL as a custom connector, then connect and sign in as the owner.
- **ChatGPT desktop app and Codex:** the MCP server form has fields for a bearer token, headers and environment variables. Leave them empty when using OAuth. After saving, use the server's sign-in or authenticate button.
- **Gemini Mac app:** custom MCP servers can be added under Settings → Extensions. Leave any token, key or header fields empty when using OAuth.
- **Start a new chat after adding the server in the ChatGPT or Codex desktop app.** A chat that was already open does not load the new tools and may try to reach the server with terminal commands such as `curl`, which can run in a sandbox without internet access and fail even though the server is reachable.

For each client, ask it to call brain_read, then approve one synthetic brain_add and read it back. Check expiry and reconnection. A 401 suggests a missing or invalid access token, audience, issuer or subject. A 403 can indicate missing permission or a browser origin mismatch. A 503 can mean the signing keys are unreachable. Inspect status codes without logging bearer tokens or private claims.

## 5. Tested clients

Live-tested on December 28, 2026 behind Tailscale Funnel with Auth0 and dynamic client registration: the Grok Bot custom connector, the ChatGPT desktop app MCP plugin (shared with Codex), and the Gemini Mac app's Extensions. Each one signed in, read the brain and saved a note. Claude was not tested live; its steps above come from Claude's documentation.
