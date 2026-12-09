"""`urdyn mcp`: serve one Brain to an MCP client over stdio.

The client (Claude Code, Claude Desktop, Codex, Cursor, any MCP host) starts
this command and exchanges newline-delimited JSON-RPC on stdin/stdout. Tools,
limits and retrieval are the local bridge's (bridge.Broker); this command
chooses the Brain, project and permissions, the client cannot change them.

Trust boundary: the client process is NOT confined. It runs on your account
and can read the Brain's files itself; the grant limits what the MCP tools do,
not what the client can do. Use bridge_launch to confine a client.
"""
import argparse
import getpass
import os
from pathlib import Path
import sys

from .bridge import MAX_INPUT, MAX_OUTPUT, Broker, Grant, encode, parse

PROFILE = 'integrated_context'
BUDGET = 12000  # the budget of the measured exam


def state_dir(brain_id):
    """Derived data of the bridge for one Brain, outside the project tree."""
    base = Path(os.environ.get('XDG_STATE_HOME') or Path.home() / '.local' / 'state')
    return base / 'urdyn' / 'bridge' / brain_id


def grant_for(brain, *, project=None, agent='mcp-client', write=True, profile=None, budget=BUDGET):
    owner = getpass.getuser() or 'owner'
    if agent == owner:
        raise ValueError('the agent name must differ from the user name')
    archive = state_dir(brain.urdyn_id)
    archive.mkdir(parents=True, exist_ok=True, mode=0o700)
    project = project or Path(brain.path).resolve().name or 'project'
    operations = {'read', 'search', 'context'} | ({'write'} if write else set())
    return Grant(Path(brain.path), brain.urdyn_id, archive, agent, owner, 'project:' + project, project,
                 frozenset(operations), retrieval_profile=PROFILE, context_budget=budget,
                 profile_path=Path(profile) if profile else None)


class StdioBroker(Broker):
    """No socket and no process binding: one client, served on this thread."""
    MAX_CALLS = None    # a long interactive session is not a one-shot launch
    MAX_WRITES = 1000

    def __init__(self, grant, *, diagnostics=False):
        super().__init__(grant, None)
        # Agents read only what they need; --diagnostics shows the full packet.
        self.agent_view = not diagnostics


MAINTENANCE_AGENT = 'urdyn-maintenance'


def refresh_token_windows(brain):
    """Encode again the token windows of the records agents wrote, after a model change.

    `urdyn mcp` and `urdyn serve` keep, outside the project, windows of every record
    an agent writes, encoded with the Brain's semantic model. Search ignores windows
    of another model, so after `urdyn semantic setup` changes the model they must be
    encoded again; windows already current are left as they are. Only derived data
    is written. Returns counts; nothing happens for a Brain never served to an agent.
    """
    import hashlib
    import json
    import sqlite3
    from . import AccessDenied
    from .token_index import RECIPE, VALUE_RECIPE
    counts = dict(rebuilt=0, current=0, failed=0)
    path = state_dir(brain.urdyn_id) / ('neural-' + hashlib.sha256(brain.urdyn_id.encode()).hexdigest() + '.sqlite')
    if not path.is_file():
        return counts
    tables = {'token_origins': RECIPE, 'token_origins_value_v1': VALUE_RECIPE}
    work = {}  # project -> [(recipe, origin)]
    from contextlib import closing
    with closing(sqlite3.connect(f'file:{path}?mode=ro', uri=True)) as db:
        present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, recipe in tables.items():
            if table not in present:
                continue
            for (raw,) in db.execute(f'SELECT origin FROM {table} ORDER BY origin_id'):
                origin = json.loads(raw)
                project = None
                if set(origin) == {'memory_id'}:
                    memory = brain.get_memory(origin['memory_id'])
                    if memory is None:
                        continue  # superseded or removed: search no longer uses it
                    try:
                        record = json.loads(memory.content)
                    except ValueError:
                        record = None
                    scope = record.get('scope') if isinstance(record, dict) else None
                    if isinstance(scope, str) and scope.startswith('project:'):
                        project = scope[len('project:'):]
                work.setdefault(project, []).append((recipe, origin))
    for project, items in work.items():
        broker = StdioBroker(grant_for(brain, project=project, agent=MAINTENANCE_AGENT))
        try:
            for recipe, origin in items:
                service = broker.board.semantic_engine.project_token_index(
                    broker.board, broker.operational, value_windows=recipe == VALUE_RECIPE)
                try:
                    receipt = service.prepare(broker.grant.principal, 'bound', origin)
                except (AccessDenied, KeyError, ValueError, OSError, sqlite3.DatabaseError):
                    counts['failed'] += 1
                    continue
                if receipt['state'] != 'ready':
                    counts['failed'] += 1
                elif receipt.get('reused'):
                    counts['current'] += 1
                else:
                    counts['rebuilt'] += 1
        finally:
            broker.close()
    return counts


def serve(broker, stdin, stdout):
    initialized = False
    while True:
        raw = stdin.readline(MAX_INPUT + 1)
        if not raw:
            return
        if len(raw) > MAX_INPUT:
            while raw and not raw.endswith(b'\n'):
                raw = stdin.readline(MAX_INPUT + 1)
            response = broker._error(None, -32600, 'Request exceeds bridge limit')
        elif not raw.strip():
            continue
        else:
            try:
                response, initialized = broker.rpc(parse(raw), initialized)
            except (ValueError, UnicodeError, RecursionError):
                response = broker._error(None, -32700, 'Invalid JSON-RPC input')
        if response is not None:
            wire = encode(response)
            if len(wire) > MAX_OUTPUT:
                wire = encode(broker._error(response.get('id'), -32603, 'Response exceeds bridge limit'))
            stdout.write(wire)
            stdout.flush()


NO_BRAIN = ('No Urdyn Brain is linked to this folder, so there are no memory tools here. '
            'The user can link one with: urdyn link FOLDER --brain DIR')


def serve_without_brain(stdin, stdout):
    """A folder with no Brain: a valid MCP server that offers no tools."""
    initialized = False
    for raw in iter(lambda: stdin.readline(MAX_INPUT + 1), b''):
        try:
            request = parse(raw) if raw.strip() and len(raw) <= MAX_INPUT else None
        except (ValueError, UnicodeError, RecursionError):
            request = None
        if not isinstance(request, dict) or 'id' not in request:
            continue
        method, identity = request.get('method'), request.get('id')
        if method == 'initialize':
            version = (request.get('params') or {}).get('protocolVersion')
            result = dict(protocolVersion=version if isinstance(version, str) else '2025-06-18',
                          capabilities={'tools': {'listChanged': False}},
                          serverInfo={'name': 'urdyn-local-bridge', 'version': '1.0.0'}, instructions=NO_BRAIN)
            initialized = True
        elif not initialized:
            result = None
        elif method == 'tools/list':
            result = {'tools': []}
        elif method == 'ping':
            result = {}
        else:
            result = None
        response = dict(jsonrpc='2.0', id=identity, result=result) if result is not None else dict(
            jsonrpc='2.0', id=identity, error=dict(code=-32601, message=NO_BRAIN))
        stdout.write(encode(response))
        stdout.flush()


def main(argv=None):
    parser = argparse.ArgumentParser(prog='urdyn mcp', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--brain', type=Path, help='directory holding the Brain (default: the one linked to this '
                        'folder, else the nearest Brain above it; see urdyn link)')
    parser.add_argument('--optional', action='store_true',
                        help='with no Brain for this folder, serve no tools instead of failing (urdyn connect uses it)')
    parser.add_argument('--project', help='project name for agent memories (default: the directory name)')
    parser.add_argument('--agent', default='mcp-client', help='name agent memories are attributed to')
    parser.add_argument('--read-only', action='store_true', help='do not offer memory_write')
    parser.add_argument('--profile', type=Path, help='Motherboard profile (see urdyn motherboard)')
    parser.add_argument('--budget', type=int, default=BUDGET, help='characters per context packet')
    parser.add_argument('--diagnostics', action='store_true',
                        help='send full results with retrieval diagnostics (for debugging; costs the client tokens)')
    args = parser.parse_args(argv)
    from urdyn import Urdyn
    from .folders import brain_for
    try:
        location = args.brain or brain_for(Path.cwd())
        if location is None and args.optional:
            print('urdyn mcp: no Brain for this folder; serving no tools', file=sys.stderr)
            serve_without_brain(sys.stdin.buffer, sys.stdout.buffer)
            return 0
        brain = Urdyn.open(location) if location else Urdyn.discover()
        if args.profile is not None and not args.profile.is_file():
            raise ValueError('Motherboard profile not found')
        if not 2000 <= args.budget <= 32768:
            raise ValueError('budget must be between 2000 and 32768 characters')
        grant = grant_for(brain, project=args.project, agent=args.agent, write=not args.read_only,
                          profile=args.profile, budget=args.budget)
    except Exception as error:  # stdout belongs to the protocol: report on stderr
        print(f'urdyn mcp: {error}', file=sys.stderr)
        return 2
    print(f'urdyn mcp: Brain {grant.brain_path}, project {grant.project}, '
          f'{"read-write" if "write" in grant.operations else "read-only"}', file=sys.stderr)
    broker = StdioBroker(grant, diagnostics=args.diagnostics)
    try:
        serve(broker, sys.stdin.buffer, sys.stdout.buffer)
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
