"""`urdyn connect`: shows changes first, edits only Urdyn's entries, reverses cleanly."""
import json
import tomllib

import pytest

from urdyn import Urdyn
from urdyn.system import connect

URDYN = '/opt/bin/urdyn'


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('URDYN_CONNECT_HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CODEX_HOME', raising=False)
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path / 'state'))
    (tmp_path / 'home').mkdir()
    return tmp_path / 'home'


@pytest.fixture
def brain(tmp_path):
    return Urdyn.create(tmp_path / 'osteria', 'general')


def run(*argv):
    return connect.main(list(argv) + ['--command', URDYN]) if argv[0] != '--remove' else connect.disconnect_main(list(argv[1:]))


CODEX = '''model = "some-model"

[projects."/home/u/work"]
trust_level = "trusted"

[mcp_servers.urdyn]
command = "/old/urdyn"
args = ["mcp", "--brain", "/old/brain"]

[mcp_servers.other]
url = "https://example.invalid/mcp"
'''


def test_dry_run_changes_nothing(home, brain, capsys):
    config = home / '.codex' / 'config.toml'
    config.parent.mkdir()
    config.write_text(CODEX)
    assert run('codex', '--brain', str(brain.path)) == 0
    out = capsys.readouterr().out
    assert '+args = ["mcp", "--brain"' in out and 'Nothing was changed' in out
    assert config.read_text() == CODEX and not (home / '.codex' / 'hooks.json').exists()


def test_codex_replaces_only_its_table_and_keeps_a_backup(home, brain):
    config = home / '.codex' / 'config.toml'
    config.parent.mkdir()
    config.write_text(CODEX)
    assert run('codex', '--brain', str(brain.path), '--apply') == 0
    data = tomllib.loads(config.read_text())
    assert data['model'] == 'some-model' and data['mcp_servers']['other']['url'].startswith('https://')
    assert data['projects']['/home/u/work']['trust_level'] == 'trusted'
    server = data['mcp_servers']['urdyn']
    assert server['command'] == URDYN and server['args'][:3] == ['mcp', '--brain', str(brain.path)]
    assert server['args'][3:] == ['--agent', 'codex']
    assert (home / '.codex' / 'config.toml.urdyn-backup').read_text() == CODEX
    hooks = json.loads((home / '.codex' / 'hooks.json').read_text())
    command = hooks['hooks']['SessionStart'][0]['hooks'][0]['command']
    assert command.startswith(URDYN + ' hook session-start --brain ')
    # connecting again changes nothing
    assert connect.plan('codex', brain=brain.path, urdyn=URDYN)[0] == []


def test_codex_disconnect_removes_only_urdyn(home, brain):
    config = home / '.codex' / 'config.toml'
    config.parent.mkdir()
    config.write_text(CODEX)
    run('codex', '--brain', str(brain.path), '--apply')
    assert run('--remove', 'codex', '--apply') == 0
    data = tomllib.loads(config.read_text())
    assert 'urdyn' not in data['mcp_servers'] and 'other' in data['mcp_servers']
    assert not json.loads((home / '.codex' / 'hooks.json').read_text()).get('hooks')


def test_claude_hook_keeps_other_settings_and_hooks(home, brain):
    settings = home / '.claude' / 'settings.json'
    settings.parent.mkdir()
    other = {'type': 'command', 'command': 'echo mine'}
    settings.write_text(json.dumps({'theme': 'dark', 'hooks': {'SessionStart': [{'hooks': [other]}],
                                                              'Stop': [{'hooks': [other]}]}}))
    changes, commands, _ = connect.plan('claude-code', brain=brain.path, urdyn=URDYN)
    assert commands[-1][:5] == ['claude', 'mcp', 'add', '--scope', 'user']
    for change in changes:
        change.apply()
    data = json.loads(settings.read_text())
    assert data['theme'] == 'dark' and data['hooks']['Stop'] == [{'hooks': [other]}]
    starts = data['hooks']['SessionStart']
    assert starts[0] == {'hooks': [other]} and 'hook session-start' in starts[1]['hooks'][0]['command']
    for change in connect.plan('claude-code', remove=True)[0]:
        change.apply()
    data = json.loads(settings.read_text())
    assert data['hooks']['SessionStart'] == [{'hooks': [other]}] and data['theme'] == 'dark'


def test_json_clients_keep_other_servers(home, brain):
    path = home / '.gemini' / 'config' / 'mcp_config.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'mcpServers': {'files': {'command': 'x'}}}))
    assert run('agy', '--brain', str(brain.path), '--apply') == 0
    servers = json.loads(path.read_text())['mcpServers']
    assert servers['files'] == {'command': 'x'} and servers['urdyn']['args'][-2:] == ['--agent', 'antigravity']
    assert run('--remove', 'antigravity', '--apply') == 0
    assert json.loads(path.read_text())['mcpServers'] == {'files': {'command': 'x'}}


def test_gemini_cli_settings_keep_everything_else(home, brain):
    path = home / '.gemini' / 'settings.json'
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'theme': 'GitHub', 'mcpServers': {'files': {'command': 'x'}}}))
    assert run('gemini', '--apply') == 0
    data = json.loads(path.read_text())
    assert data['theme'] == 'GitHub' and data['mcpServers']['files'] == {'command': 'x'}
    assert data['mcpServers']['urdyn'] == {'command': URDYN, 'args': ['mcp', '--optional', '--agent', 'gemini']}
    assert run('--remove', 'gemini', '--apply') == 0
    assert json.loads(path.read_text())['mcpServers'] == {'files': {'command': 'x'}}


def test_opencode_is_registered_with_its_own_command(home):
    changes, commands, notes = connect.plan('opencode', urdyn=URDYN)
    assert changes == []
    assert commands == [['opencode', 'mcp', 'add', 'urdyn', '--global', '--', URDYN,
                         'mcp', '--optional', '--agent', 'opencode']]
    changes, commands, notes = connect.plan('opencode', remove=True)
    assert changes == [] and commands == [] and any('opencode.json' in note for note in notes)


def test_invalid_json_is_never_overwritten(home, brain):
    path = home / '.cursor' / 'mcp.json'
    path.parent.mkdir()
    path.write_text('{broken')
    assert run('cursor', '--brain', str(brain.path), '--apply') == 2
    assert path.read_text() == '{broken'


def test_session_brief_lists_open_tasks_and_decisions(home, brain, capsys):
    from urdyn.system.bridge_stdio import StdioBroker, grant_for
    broker = StdioBroker(grant_for(brain, agent='codex'))
    for key, value, role in (('menu', 'Il menu cambia il lunedì.', 'decision'),
                             ('forno', 'Chiamare il tecnico del forno.', 'task')):
        broker.call('memory_write', dict(key=key, value=value, role=role, source='detto dal titolare'))
    broker.close()
    text = connect.session_brief(brain)
    assert 'forno: Chiamare il tecnico del forno.' in text and 'menu: Il menu cambia il lunedì.' in text
    assert 'memory_search' in text and len(text) <= connect.BRIEF_CHARS
    assert connect.hook_main(['session-start', '--brain', str(brain.path)]) == 0
    assert 'Open tasks:' in capsys.readouterr().out


def test_hook_never_fails_the_session(tmp_path, capsys):
    assert connect.hook_main(['session-start', '--brain', str(tmp_path / 'missing')]) == 0
    assert capsys.readouterr().out == ''


def test_reconnecting_keeps_the_existing_agent_name(home, brain):
    path = home / '.gemini' / 'config' / 'mcp_config.json'
    path.parent.mkdir(parents=True)
    original = json.dumps({'mcpServers': {'urdyn': {'command': URDYN,
                                                    'args': ['mcp', '--brain', str(brain.path), '--agent', 'agy']}}})
    path.write_text(original)
    assert connect.plan('antigravity', brain=brain.path, urdyn=URDYN)[0] == []
    assert path.read_text() == original


def test_the_command_keeps_the_stable_symlink(tmp_path, monkeypatch):
    real = tmp_path / 'venv' / 'bin' / 'urdyn'
    real.parent.mkdir(parents=True)
    real.write_text('#!/bin/sh\n')
    link = tmp_path / 'bin' / 'urdyn'
    link.parent.mkdir()
    link.symlink_to(real)
    monkeypatch.setattr('sys.argv', [str(link)])
    assert connect.urdyn_command() == str(link)
