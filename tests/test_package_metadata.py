"""Package metadata that clients and registries read must agree with the package."""
import json
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_server_json_matches_the_package():
    project = tomllib.loads((ROOT / 'pyproject.toml').read_text())['project']
    server = json.loads((ROOT / 'server.json').read_text())
    package, = server['packages']
    assert server['version'] == package['version'] == project['version']
    assert package['identifier'] == project['name'] and package['registryType'] == 'pypi'
    assert project['scripts'][project['name']] == project['scripts']['urdyn']  # what uvx runs
    assert [a['value'] for a in package['packageArguments']] == ['mcp', '--optional']
    assert len(server['description']) <= 100
    assert f"mcp-name: {server['name']} -->" in (ROOT / project['readme']).read_text()
