"""Installed qualification: set explicit clean-environment executable paths."""
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest


def test_installed_two_environment_transport(tmp_path):
    names=['URDYN_TEST_CLI_A','URDYN_TEST_CLI_B','URDYN_TEST_PYTHON_B']
    if not all(os.environ.get(n) for n in names):pytest.skip('Requires two explicitly installed wheel environments')
    example=Path(__file__).resolve().parents[1]/'examples/engine_json_transport_client.py'
    env={k:v for k,v in os.environ.items() if k not in ('PYTHONPATH','PYTHONHOME','VIRTUAL_ENV')}
    cmd=[sys.executable,'-I','-B',str(example),'--cli-a',env[names[0]],'--cli-b',env[names[1]],'--python-b',env[names[2]],'--root',str(tmp_path/'consumer')]
    result=subprocess.run(cmd,cwd=tmp_path,env=env,capture_output=True,text=True,timeout=180)
    assert result.returncode==0,(result.stdout,result.stderr)
    summary=json.loads(result.stdout)
    assert summary['passed'] and summary['canonical_payload_equal']
    assert summary['pythonpath'] is None and len(summary['interruptions'])==2
    output=os.environ.get('URDYN_TEST_EVIDENCE_DIR')
    if output:
        import shutil
        dest=Path(output);dest.mkdir()
        for name in ['summary.json','calls.json','canonical-before.json','canonical-after.json']:
            shutil.copyfile(tmp_path/'consumer'/name,dest/name)
