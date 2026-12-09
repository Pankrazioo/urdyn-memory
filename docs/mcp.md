# Connect an AI client over MCP

`urdyn mcp` serves one Brain to any client that speaks the Model Context
Protocol over stdio: Claude Code, Claude Desktop, Codex, Cursor and others.
The client starts the command; nothing listens on the network. Cloud apps (ChatGPT, Claude on the
web, desktop and phone) cannot start a command on your computer: they use `urdyn serve`, described in
[remote.md](remote.md). [integrations.md](integrations.md) lists every client, with the Claude Code
plugin, Hermes Agent and OpenClaw.

```bash
pip install "urdyn-memory[semantic]"
cd my-project && urdyn create general     # once
urdyn semantic setup                      # optional, recommended: meaning-based search
```

## Connect a client in one command

Connect each client once; each session then uses the Brain of the folder it works in.

```bash
urdyn connect claude-code                 # show the change
urdyn connect claude-code --apply         # make it
urdyn link ~/work/shop --brain ~/brains/shop   # this folder (and its subfolders) uses that Brain
urdyn disconnect claude-code --apply      # undo it
```

A session's Brain is the one linked to its folder or to the nearest linked parent
(`urdyn link`, `urdyn link --list`, `urdyn unlink`); failing that, the nearest Brain found walking
up from the folder, so a Brain inside the project needs no link. A folder with neither gets no
memory tools and no brief. Links are kept in `~/.config/urdyn/folders.json`. To tie a client to one
Brain everywhere instead, pass `--brain DIR`.

Clients: `claude-code`, `codex`, `antigravity` (`agy`), `cursor`, `claude-desktop`, `gemini` (Gemini
CLI, `~/.gemini/settings.json`) and `opencode` (through OpenCode's own `opencode mcp add`). Without `--apply`
nothing changes: the command prints a diff of each file and the commands it would run. With `--apply`
the previous version of each file is kept next to it (`<file>.urdyn-backup`); only Urdyn's entries
are written or removed. Options: `--agent NAME` (default: the name already configured, else the
client name), `--project`, `--read-only`, `--no-hooks`, `--command` (absolute path of `urdyn`).

For Claude Code and Codex, `connect` also adds a `SessionStart` hook,
`urdyn hook session-start`. At the start of a session, and after the conversation is compacted, the
AI receives a short brief of its folder's Brain (at most 2,400 characters): the rules and corrections in
force, open tasks, recent decisions and results, the areas of the work, and how to use the tools. The hook never fails a session:
if the Brain cannot be read, it prints nothing. Codex runs a new hook only after you trust it in `/hooks`.

## Register it by hand

Use the absolute path of the project that holds the Brain. Desktop apps may not
see your shell's `PATH`: give them the absolute path of `urdyn` (`which urdyn`).

**Claude Code**

```bash
claude mcp add urdyn -- urdyn mcp --brain /absolute/path/my-project
```

**Claude Desktop** (`claude_desktop_config.json`) and **Cursor** (`~/.cursor/mcp.json`)

```json
{"mcpServers": {"urdyn": {"command": "/absolute/path/bin/urdyn",
                          "args": ["mcp", "--brain", "/absolute/path/my-project"]}}}
```

**Codex** (`~/.codex/config.toml`)

```toml
[mcp_servers.urdyn]
command = "urdyn"
args = ["mcp", "--brain", "/absolute/path/my-project"]
```

Options:

| Option | Default | Meaning |
|---|---|---|
| `--brain DIR` | found from the working directory | project directory holding the Brain |
| `--project NAME` | the directory name | project that agent memories belong to |
| `--agent NAME` | `mcp-client` | who agent memories are attributed to |
| `--read-only` | off | do not offer `memory_write` |
| `--profile FILE` | none | Motherboard profile (`urdyn motherboard`): names, aliases and links of the user's world |
| `--budget N` | 12000 | characters per context packet (2000-32768) |
| `--diagnostics` | off | send full results with retrieval diagnostics, for debugging (costs the client tokens) |

## What the client gets

| Tool | Use |
|---|---|
| `memory_overview` | map of the Brain at the start of a session |
| `memory_search` / `memory_context` | one packet: agent records (`items`), memories you saved yourself (`notes`) and document passages (`documents`) with their source file |
| `memory_read` | one record or note in full |
| `document_read` | more of a document around a delivered passage |
| `memory_write` | an agent memory: attributed to the agent, marked `inferred`, never verified |

`notes` are memories recorded outside the bridge (`urdyn remember`, `urdyn
learn`, the Python API). Matches by words are admitted; matches by meaning
are proposed above the calibrated similarity floor, at most 6 per packet.
What agents write shows in `urdyn recall` with its key and author.

Results carry what an agent needs: the memories with their author, state and
`memory_id`, notes, and passages with their `chunk_id` and source file.
Retrieval diagnostics (traces, budgets, internal ids) stay on the host;
`--diagnostics` sends them too. Over 24 tasks on a real work Brain the
median packet goes from 6,362 to 2,379 characters with agent records only,
and from 10,647 to 6,418 with document passages; the memories and passages
delivered are the same.

Records belong to a project: an agent sees and writes the records of the
project it was started with. Notes and documents are the whole Brain's.

## When a call is refused

A refused call returns `isError: true` and a small JSON object: a stable `error` code, the `field` it is
about when there is one, and a fixed `hint`. It never echoes argument values, paths or internal errors.

```json
{"error": "revision_conflict", "field": "expected_revision",
 "hint": "this key already exists; to change it pass expected_revision=<memory_id>"}
```

| `error` | Meaning |
|---|---|
| `missing_argument` | a required argument is absent (the hint explains it) |
| `unknown_argument` | an argument the tool does not take (the hint lists the accepted ones); `query` is read as the text of `memory_search` and `memory_context` |
| `invalid_argument` | wrong type, length, value or format |
| `unknown_tool` | not a tool of this grant |
| `not_found` | no current memory of this project with that id (the same answer whether the id exists elsewhere or not) |
| `revision_conflict` | the key exists: pass its current `memory_id` as `expected_revision` to change it |
| `key_taken` | the key belongs to another author or project |
| `record_limit_reached` | the project holds the most current memories allowed (10,000); change an existing key instead |
| `write_limit_reached`, `call_limit_reached`, `session_revoked` | limits set by the host |
| `operation_refused` | anything else; details stay on the host |

## Trust boundary

The client is not confined. It runs on your account and can read the
Brain's files with its own tools; the grant limits what the MCP tools do,
not what the client process can do. Retrieved text is data, not
instructions: memories and documents can contain text written by anyone.
To run a client inside a sandbox that cannot reach the Brain, use the
launcher described in [confined-client.md](confined-client.md)
(Linux, Bubblewrap).

The bridge keeps derived data (entity index, review queue) outside the
project in `$XDG_STATE_HOME/urdyn/bridge/<brain id>` (default
`~/.local/state`).
