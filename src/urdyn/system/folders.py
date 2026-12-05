"""Which Brain a working folder uses: connect a client once, work anywhere.

    urdyn link ~/work/shop --brain ~/brains/shop    # this folder uses that Brain
    urdyn link --list
    urdyn unlink ~/work/shop

A client connected without a fixed Brain (`urdyn connect CLIENT`) starts
`urdyn mcp --optional` and the session hook in the folder of each session.
The Brain is the one linked to that folder or to its nearest parent; failing
that, the nearest Brain found walking up from the folder (a Brain inside the
project). A folder with neither gets no memory tools and no brief.

Links are kept in `$XDG_CONFIG_HOME/urdyn/folders.json` (default
`~/.config/urdyn/folders.json`): one file, owned by the user, outside every
project and every Brain.
"""
import argparse
import json
import os
from pathlib import Path
import sys

VERSION = 1


def registry_path():
    base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / 'urdyn' / 'folders.json'


def links():
    """{folder: brain} as absolute paths; an unreadable registry counts as empty."""
    try:
        data = json.loads(registry_path().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get('version') != VERSION or not isinstance(data.get('links'), dict):
        return {}
    return {str(k): str(v) for k, v in data['links'].items() if isinstance(k, str) and isinstance(v, str)}


def _save(mapping):
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(dict(version=VERSION, links=dict(sorted(mapping.items()))), indent=2) + '\n',
                    encoding='utf-8')
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def link(folder, brain):
    from urdyn import Urdyn
    folder, brain = Path(folder).expanduser().resolve(), Path(brain).expanduser().resolve()
    if not folder.is_dir():
        raise ValueError(f'{folder} is not a directory')
    Urdyn.open(brain)  # refuses a directory without a Brain
    mapping = links()
    mapping[str(folder)] = str(brain)
    _save(mapping)
    return folder, brain


def unlink(folder):
    folder = Path(folder).expanduser().resolve()
    mapping = links()
    if mapping.pop(str(folder), None) is None:
        return False
    _save(mapping)
    return True


def brain_for(folder):
    """The Brain directory for `folder`: linked folder (nearest), else the nearest Brain above it, else None."""
    if not folder:
        return None
    try:
        folder = Path(folder).expanduser().resolve()
    except (OSError, RuntimeError):
        return None
    mapping = links()
    for candidate in (folder, *folder.parents):
        if str(candidate) in mapping:
            return Path(mapping[str(candidate)])
    from urdyn import Urdyn
    try:
        return Path(Urdyn.discover(folder).path)
    except Exception:
        return None


def main(argv=None, *, remove=False):
    name = 'urdyn unlink' if remove else 'urdyn link'
    parser = argparse.ArgumentParser(prog=name, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('folder', nargs='?', default='.', help='working folder (default: this one)')
    if not remove:
        parser.add_argument('--brain', type=Path, help='directory holding the Brain this folder uses')
        parser.add_argument('--list', action='store_true', help='show the linked folders')
    args = parser.parse_args(argv)
    try:
        if not remove and args.list:
            for folder, brain in links().items():
                print(f'{folder} -> {brain}')
            return 0
        if remove:
            folder = Path(args.folder).expanduser().resolve()
            print(f'{folder}: link removed' if unlink(folder) else f'{folder} was not linked')
            return 0
        if args.brain is None:
            parser.error('--brain is required')
        folder, brain = link(args.folder, args.brain)
        print(f'{folder} -> {brain}')
        return 0
    except Exception as error:
        print(f'{name}: {error}', file=sys.stderr)
        return 2


def unlink_main(argv=None):
    return main(argv, remove=True)
