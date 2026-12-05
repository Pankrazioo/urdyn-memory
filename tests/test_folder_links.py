"""Connect once: each session uses the Brain of its folder, or none."""
import io
import json
import subprocess
import sys

import pytest
from pathlib import Path

import urdyn

from urdyn import Urdyn
from urdyn.system import connect, folders
from urdyn.system.bridge_stdio import serve_without_brain


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'config'))
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    monkeypatch.setenv('URDYN_CONNECT_HOME', str(tmp_path / 'home'))
    (tmp_path / 'home').mkdir()
    shared = Urdyn.create(tmp_path / 'brains' / 'shop', 'general')
    work = tmp_path / 'work' / 'shop'
    (work / 'src').mkdir(parents=True)
    inside = tmp_path / 'work' / 'blog'
    inside.mkdir()
    own = Urdyn.create(inside, 'general')
    elsewhere = tmp_path / 'work' / 'other'
    elsewhere.mkdir()
    return dict(shared=shared, work=work, inside=inside, own=own, elsewhere=elsewhere, tmp=tmp_path)


def test_linked_folder_and_its_subfolders_use_the_linked_brain(world):
    folders.link(world['work'], world['shared'].path)
    assert folders.brain_for(world['work'] / 'src') == world['shared'].path.resolve()
    assert folders.brain_for(world['inside']) == world['own'].path.resolve()  # a Brain inside the project
    assert folders.brain_for(world['elsewhere']) is None
    assert folders.unlink(world['work']) and folders.brain_for(world['work']) is None


def test_link_refuses_a_directory_without_a_brain(world):
    with pytest.raises(Exception):
        folders.link(world['work'], world['elsewhere'])
    assert folders.links() == {}


def test_hook_follows_the_session_folder(world, monkeypatch, capsys):
    folders.link(world['work'], world['shared'].path)
    for cwd, expected in ((world['work'], 'shop'), (world['elsewhere'], None)):
        monkeypatch.setattr('sys.stdin', io.StringIO(json.dumps({'cwd': str(cwd), 'hook_event_name': 'SessionStart'})))
        assert connect.hook_main(['session-start']) == 0
        out = capsys.readouterr().out
        assert (f'project {expected}' in out) if expected else out == ''


def test_server_without_brain_offers_no_tools():
    stdin = io.BytesIO(b''.join(json.dumps(m).encode() + b'\n' for m in (
        {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}},
        {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
        {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'memory_search', 'arguments': {}}})))
    stdout = io.BytesIO()
    serve_without_brain(stdin, stdout)
    replies = {r['id']: r for r in map(json.loads, stdout.getvalue().splitlines())}
    assert 'urdyn link' in replies[1]['result']['instructions']
    assert replies[2]['result'] == {'tools': []} and 'error' in replies[3]


def test_mcp_starts_in_the_folder(world):
    folders.link(world['work'], world['shared'].path)
    init = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}})
    listing = json.dumps({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
    code = 'import sys; from urdyn._cli import main; sys.exit(main(sys.argv[1:]))'
    def tools(cwd):
        run = subprocess.run([sys.executable, '-c', code, 'mcp', '--optional', '--agent', 'codex'], cwd=cwd,
                             input=f'{init}\n{listing}\n', capture_output=True, text=True, timeout=60,
                             env=dict(__import__('os').environ, PYTHONPATH=str(Path(urdyn.__file__).parents[1])))
        return [t['name'] for t in json.loads(run.stdout.splitlines()[1])['result']['tools']]
    assert 'memory_search' in tools(world['work'] / 'src')
    assert tools(world['elsewhere']) == []


def test_connect_without_brain_registers_the_folder_aware_mode(world):
    changes, _, notes = connect.plan('codex', urdyn='/opt/bin/urdyn')
    config = next(c for c in changes if c.path.name == 'config.toml').after
    assert 'args = ["mcp", "--optional", "--agent", "codex"]' in config
    hook = next(c for c in changes if c.path.name == 'hooks.json').after
    assert '"/opt/bin/urdyn hook session-start"' in hook
    assert any('urdyn link' in n for n in notes)
