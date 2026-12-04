# Connect an AI client over MCP

`urdyn mcp` serves one Brain to any client that speaks the Model Context
Protocol over stdio: Claude Code, Claude Desktop, Codex, Cursor and others.
The client starts the command; nothing listens on the network.

```bash
pip install "urdyn-memory[semantic]"
cd my-project && urdyn create general     # once
urdyn semantic setup                      # optional, recommended: meaning-based search
```

## Register it in your client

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

Records belong to a project: an agent sees and writes the records of the
project it was started with. Notes and documents are the whole Brain's.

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
