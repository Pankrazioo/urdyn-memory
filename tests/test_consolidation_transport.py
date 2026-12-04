"""Installed interprocess continuity; never described as live-model acceptance."""
import json
import os
from pathlib import Path
import subprocess
import sys
import pytest


def test_installed_consolidation_a_b_a_and_restore(tmp_path):
    a=os.environ.get('URDYN_TEST_CLI_A');b=os.environ.get('URDYN_TEST_PYTHON_B')
    if not a or not b:pytest.skip('Requires two explicitly installed wheel environments')
    script=Path(__file__).resolve().parent/'support'/'consolidation_transport.py'
    result=subprocess.run([sys.executable,'-I','-B',str(script),'--python-a',str(Path(a).with_name('python')),
        '--python-b',b,'--root',str(tmp_path/'installed'),'--source','test-installed-consolidation'],capture_output=True,text=True,timeout=180)
    assert result.returncode==0,(result.stdout,result.stderr)
    report=json.loads(result.stdout)
    assert report['passed'] and report['a_to_b'] and report['b_to_a'] and report['restore']


def test_host_client_refuses_write_without_grant(tmp_path):
    from urdyn import Urdyn
    brain=Urdyn.create(tmp_path/'Brain','general')
    evidence=brain.add_evidence('Synthetic owner statement')
    # Source subprocess uses the active test environment, installed-path test above
    # separately removes PYTHONPATH and executes two isolated installations.
    command=[sys.executable,'-B','-m','urdyn.system.client','record','--brain-path',str(brain.path),
             '--brain-id',brain.urdyn_id,'--principal','codex','--owner','codex','--scope','synthetic','--brain-kind','project']
    payload=dict(key='test',category='decision',value='Keep the local path.',origin='declared',evidence_ids=[evidence.evidence_id],organization=dict(project='Harbor',role='decision'))
    result=subprocess.run(command,input=json.dumps(payload),capture_output=True,text=True)
    assert result.returncode==2 and json.loads(result.stdout)['error']['code']=='denied'
    assert brain.state()==[]
    payload['brain']='foreign'
    result=subprocess.run(command+['--grant-write'],input=json.dumps(payload),capture_output=True,text=True)
    assert result.returncode==2 and brain.state()==[]
