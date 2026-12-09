# Remote apps: ChatGPT and Claude (`urdyn serve`)

`urdyn mcp` serves a Brain to an AI client running on the same computer. ChatGPT and Claude on the web,
on the desktop and on the phone run their AI in the provider's cloud: they reach a tool only through an
MCP server on the internet, over HTTPS, and only after the user signs in. `urdyn serve` is that server.
It serves one or more Brains over MCP Streamable HTTP and asks every app to sign in with OAuth 2.1; you
approve each app on a page that asks for your Urdyn password.

```text
ChatGPT / Claude (cloud) --HTTPS--> your tunnel or proxy --> urdyn serve (127.0.0.1:8765) --> Brain
```

What an app reads leaves this computer: the provider receives every search result the app asks for,
and its own data policies apply to it. Serve only the Brains you are willing to share with that
provider, and prefer `--read-only` for Brains that hold other people's data.

## Set up

1. Install Urdyn with semantic search. Chat apps ask in everyday words; semantic search finds a memory
   by meaning, not only by its words:

   ```bash
   pipx install "urdyn-memory[semantic]"
   cd ~/brains/bakery && urdyn semantic setup
   ```

2. Choose the password that approves apps. It is stored as a scrypt hash, never in clear:

   ```bash
   urdyn serve password
   ```

3. Give the server a public HTTPS address. `urdyn serve` listens only on `127.0.0.1`; a tunnel or a
   reverse proxy that you run forwards HTTPS to it. For example:

   - Tailscale Funnel: `tailscale funnel 8765` publishes `https://MACHINE.TAILNET.ts.net`.
   - Cloudflare Tunnel: a named tunnel with a fixed hostname that points to `http://127.0.0.1:8765`.
     A quick tunnel (`cloudflared tunnel --url ...`) gets a new address every time it starts, and every
     app then has to sign in again.
   - A reverse proxy such as Caddy on a machine with a domain name.

   The address must stay the same: every token is issued for it.

4. Start the server with that address:

   ```bash
   urdyn serve --brain ~/brains/bakery --public-url https://MACHINE.TAILNET.ts.net
   ```

   Each Brain gets the endpoint `PUBLIC-URL/NAME/mcp`, where NAME is the Brain's folder name
   (`bakery`), or the name given as `--brain NAME=DIR`. `--brain` can be repeated.

5. Add the endpoint to the app. The menus change from time to time; at the time of writing:

   - **Claude** (all plans; web, desktop and mobile): Customize, Connectors, `+`, *Add custom
     connector*; paste `https://MACHINE.TAILNET.ts.net/bakery/mcp` and add it. On Team and Enterprise
     plans an owner adds the connector for the organization first.
   - **ChatGPT** (plans with developer mode): turn developer mode on in the advanced settings, then
     add an MCP server (in Settings, under Plugins or Apps) with the same URL, the Streamable HTTP
     transport and OAuth sign-in.

6. The app opens the approval page. It shows which app asks, from which site (for apps that publish a
   client metadata document, such as Claude Code), which Brain, and where the browser goes back to.
   Type your Urdyn password, keep or clear *Allow saving new memories*, and approve.

## What an app can do

- It sees the same tools as a local agent: `memory_overview`, `memory_context`, `memory_search`,
  `memory_read`, `document_read`, and `memory_write` unless the app was approved read-only or the
  server runs with `--read-only`. Every tool is marked read-only or not, so the app can ask you before
  it writes.
- Memories it writes are signed with the app's name (`chatgpt`, `claude`, `claude-code`), never with
  yours, and stay unverified until someone confirms them. Their project is the Brain's folder name, the
  same one local agents use, so local and remote agents see each other's records.
- At connection the app receives short usage guidance: search before answering about your work, say
  where an answer comes from, save decisions when asked. This guidance is new in 0.6.0 and has not been
  measured with real apps yet.

## Manage connections

```bash
urdyn serve list                      # apps and tokens: Brain, access, author name, last use
urdyn serve revoke c-1a2b3c4d5e6f7a8b # disconnect one; it must sign in again
urdyn serve token hermes --brain bakery --read-only --days 30
```

`urdyn serve token` creates a fixed bearer token for a client that sends an `Authorization` header
instead of signing in: an agent on another machine, a script. It is shown once, works only on that
Brain's endpoint, and keeps working if the public address changes. A revoked connection stops at its
next request, even while the server runs.

## Security

- Sign-in follows the MCP authorization specification: protected resource metadata (RFC 9728) for
  each Brain, authorization server metadata (RFC 8414), client ID metadata documents and dynamic client
  registration (RFC 7591), the authorization code flow with PKCE S256 only, the `resource` parameter
  (RFC 8707) that binds every token to one Brain, and `iss` in every authorization response (RFC 9207).
- Access tokens last one hour, refresh tokens thirty days. A refresh token is replaced at each use;
  presenting a replaced one again closes the whole connection, because one of the two copies was
  stolen. `urdyn serve revoke` and token revocation (RFC 7009) close it at once.
- Only SHA-256 hashes of tokens are stored, in `~/.local/state/urdyn/serve/state.json` (mode 0600, in
  a 0700 folder; `XDG_STATE_HOME` moves it).
- After five wrong passwords within fifteen minutes the approval page refuses every attempt, including
  the right one, for fifteen minutes. Anyone who can reach the page can trigger this lockout: it delays
  you, it does not let them in.
- A client metadata document is fetched only from a public HTTPS host on port 443: the name is resolved
  once, every address must be public, the connection goes to that address, redirects are not followed,
  and size and time are capped. `--no-metadata-documents` turns the fetch off; apps then register.
- Requests must name this server's host; browser requests from other sites are refused (Origin check);
  bodies are capped (64 KiB for MCP, 16 KiB for forms); at most 32 requests run at once and 32 MCP
  sessions stay open (one hour idle). Logs never contain tokens or query strings.

## Limits

- One owner per server: the password approves every app. There are no separate user accounts.
- No server-to-client stream: `GET` on an endpoint answers 405, and every answer is a single JSON
  response. Urdyn's tools do not need streaming.
- Protocol revisions 2024-11-05 to 2025-11-25. Clients of the 2026-07-28 revision probe first and fall
  back to the initialize handshake, as the official MCP Python SDK 2.3, Claude Code and Codex do.
- Checked with the official MCP Python SDK client (sign-in discovered from the 401 challenge,
  registration, approval, PKCE, refresh, static tokens, both handshakes). Not yet checked against the
  ChatGPT and Claude apps themselves, which need a public address.

## On this computer only

Without `--public-url` the server is for this computer only, at `http://127.0.0.1:8765/NAME/mcp`, for
local clients that speak HTTP. For local agents `urdyn mcp` over stdio is simpler and needs no sign-in;
see [mcp.md](mcp.md).
