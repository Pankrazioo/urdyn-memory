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

    def __init__(self, grant):
        super().__init__(grant, None)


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


def main(argv=None):
    parser = argparse.ArgumentParser(prog='urdyn mcp', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--brain', type=Path, help='project directory holding the Brain (default: found from here)')
    parser.add_argument('--project', help='project name for agent memories (default: the directory name)')
    parser.add_argument('--agent', default='mcp-client', help='name agent memories are attributed to')
    parser.add_argument('--read-only', action='store_true', help='do not offer memory_write')
    parser.add_argument('--profile', type=Path, help='Motherboard profile (see urdyn motherboard)')
    parser.add_argument('--budget', type=int, default=BUDGET, help='characters per context packet')
    args = parser.parse_args(argv)
    from urdyn import Urdyn
    try:
        brain = Urdyn.open(args.brain) if args.brain else Urdyn.discover()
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
    broker = StdioBroker(grant)
    try:
        serve(broker, sys.stdin.buffer, sys.stdout.buffer)
    except KeyboardInterrupt:
        pass
    finally:
        broker.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
