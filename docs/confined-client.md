# Confined MCP client (Linux)

`urdyn mcp` serves a Brain to a client that runs on your account: the grant
limits what the MCP tools do, not what the client process can read. When the
client must not reach the Brain's files at all, start it through the
confined launcher. It runs the whole client process tree in a Bubblewrap
sandbox and gives it only the Urdyn MCP tools of one grant.

Status: experimental, Linux only (Bubblewrap required). Supported clients:
`codex` and `claude` command-line agents.

## Run

```sh
python -I -B -m urdyn.system.bridge_launch \
  --host-policy /absolute/private-policy.json \
  --client codex --prompt-file /absolute/request.txt
```

The host policy is a regular file (not a symlink) owned by you, with no group
or other permissions (`chmod 600`):

```json
{"brain_path": "/absolute/authorized/Brain", "brain_id": "EXPECTED_CANONICAL_ID",
 "archive_root": "/absolute/authorized/reviews", "principal": "consumer-A",
 "owner": "human-owner", "scope": "project:authorized", "project": "Beacon",
 "operations": ["read", "search", "context", "write"]}
```

Optional keys: `retrieval_profile`, `context_format`, `context_budget`,
`profile_path`. Any other key is refused.

## Guarantees and limits

- The host chooses the Brain, scope, operations and mounts; the model never
  chooses paths, process identity or broker policy. There is no automatic
  downgrade to an unconfined client.
- Only the client executable and its existing authentication file
  (`~/.codex/auth.json` or `~/.claude/.credentials.json`) are mounted, read-only.
  No global client configuration is edited.
- The Brain's files are not visible inside the sandbox; the client reaches
  memory only through the broker of the grant.
- Retrieved text is data, not instructions. Memories and documents can contain
  text written by anyone.
- Confinement covers the client process tree on this machine. It does not make
  the remote model provider trustworthy: what the tools return is sent to it.
