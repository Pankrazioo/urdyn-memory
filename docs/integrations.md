# Urdyn in each AI client

Every client gets the same MCP server and the same tools. Local clients start `urdyn mcp` (stdio) on
this computer; cloud apps reach `urdyn serve` (HTTP with sign-in). Memories each client writes are
signed with its name.

| Client | How to connect | Brain of the session's folder | Brief at session start | Checked |
|---|---|---|---|---|
| Claude Code | plugin, or `urdyn connect claude-code --apply` | yes | yes | plugin installed and server started in an isolated configuration; `connect` since 0.5.1 |
| Codex | `urdyn connect codex --apply` | yes | yes (trust the hook once in `/hooks`) | since 0.5.1 |
| Antigravity CLI, Cursor, Claude Desktop | `urdyn connect agy` / `cursor` / `claude-desktop --apply` | yes | no | since 0.5.1 |
| Gemini CLI | `urdyn connect gemini --apply` | yes | no | configuration format from Gemini CLI's documentation; not run here |
| OpenCode | `urdyn connect opencode --apply` | yes | no | runs OpenCode's own `opencode mcp add`; not run here |
| Hermes Agent | `hermes mcp add` (below) | fixed Brain recommended | no | from Hermes' documentation; not run here |
| OpenClaw | its `mcp.servers` block (below) | fixed Brain recommended | no | from OpenClaw's documentation; not run here |
| ChatGPT, Claude (web, desktop, mobile) | `urdyn serve` | one endpoint per Brain | no | MCP Python SDK client; see [remote.md](remote.md) |
| Any other MCP client | `urdyn mcp --brain /absolute/path` | fixed Brain | no | |

## Claude Code plugin

The repository is also a Claude Code plugin marketplace. In Claude Code:

```text
/plugin marketplace add Pankrazioo/urdyn-memory
/plugin install urdyn@urdyn-memory
```

The plugin brings the `urdyn` MCP server, the session-start brief and a skill that tells the agent when
to search and when to save. It runs the `urdyn` command, so Urdyn must be installed
(`pipx install urdyn-memory`). Use the plugin or `urdyn connect claude-code`, not both: each registers
its own server and hook.

Codex has no plugin: Codex starts a plugin's MCP server in the plugin's own folder and does not tell it
which folder the session works in, so the server could not pick the session's Brain. `urdyn connect
codex` registers the server where Codex starts it in the session's folder.

## Hermes Agent

Hermes is a general assistant rather than a per-project agent, so give it one Brain:

```bash
hermes mcp add urdyn --command urdyn --args mcp --brain ~/brains/main --agent hermes
```

Hermes connects, lists the tools and asks which ones to enable; enable all of them, then start a new
session or run `/reload mcp`. To reach a Brain on another computer, run `urdyn serve` there, create a
token with `urdyn serve token hermes --brain main`, and add the HTTP endpoint with that token as a
bearer header.

## OpenClaw

OpenClaw keeps MCP servers under `mcp.servers` in its configuration (`openclaw mcp set` manages the
block):

```json5
{
  mcp: {
    servers: {
      urdyn: {
        command: "urdyn",
        args: ["mcp", "--brain", "/home/me/brains/main", "--agent", "openclaw"],
      },
    },
  },
}
```

## Any other client

A client that starts stdio servers runs:

```bash
urdyn mcp --brain /absolute/path/to/brain --agent CLIENT-NAME
```

`--read-only` hides `memory_write`; `--project NAME` changes the project its memories belong to. See
[mcp.md](mcp.md) for the tools, the options and the trust boundary.
