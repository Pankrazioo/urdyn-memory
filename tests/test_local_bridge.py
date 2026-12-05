"""Local broker permissions and actual Linux process confinement, synthetic only."""
import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import pytest
from urdyn import Urdyn
from urdyn.system.bridge import Broker, Grant, parse
from urdyn.system.bridge_launch import Session


@pytest.fixture
def lab(tmp_path):
    brain=Urdyn.create(tmp_path/'Brain','general')
    grant=Grant(brain.path,brain.urdyn_id,tmp_path/'reviews','session-A','host-owner','project:bridge','Harbor',
                frozenset({'read','search','context','write'}))
    return brain,grant


def broker(lab,tmp_path):
    return Broker(lab[1],tmp_path/'bridge.sock')


def call(b,name,args):
    result,_=b.rpc(dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name=name,arguments=args)),True)
    return result['result']


def statement(**extra):
    return dict(key='decision',value='Keep the bounded local transport.',role='decision',source='Synthetic agent statement',**extra)


def test_handshake_does_not_trust_client_name(lab,tmp_path):
    b=broker(lab,tmp_path)
    try:
        response,state=b.rpc(dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-06-18',clientInfo=dict(name='host-owner',version='fake'))),False)
        assert state and response['result']['capabilities']['tools']
        assert b.grant.principal=='session-A'
        response,_=b.rpc(dict(jsonrpc='2.0',id=3,method='tools/list'),True)
        assert len(response['result']['tools'])==4
        assert b.rpc(dict(jsonrpc='2.0',method='tools/call',params=dict(name='memory_write',arguments=statement())),True)[0] is None
        assert lab[0].state()==[]
    finally:b.close()


@pytest.mark.parametrize('field,value',[('principal','host-owner'),('brain','foreign'),('scope','private'),('origin','verified'),('importance','critical'),('evidence_ids',[])])
def test_model_cannot_select_identity_scope_or_authority(lab,tmp_path,field,value):
    b=broker(lab,tmp_path)
    try:
        assert call(b,'memory_write',dict(statement(),**{field:value}))['isError']
        assert lab[0].state()==[] and lab[0].evidence_tail()==0
    finally:b.close()


def test_write_retry_revision_and_attributed_evidence(lab,tmp_path):
    b=broker(lab,tmp_path)
    try:
        first=json.loads(call(b,'memory_write',statement())['content'][0]['text'])
        again=json.loads(call(b,'memory_write',statement())['content'][0]['text'])
        assert first['memory_id']==again['memory_id'] and again['reused']
        assert len(lab[0].state())==1
        memory=lab[0].get_memory(first['memory_id']);assert memory.epistemic_state=='inferred'
        assert lab[0].get_evidence(memory.evidence_ids[0]).kind=='user_statement'
        revised=statement(expected_revision=first['memory_id']);revised['value']='Retain the exact original stdout.'
        reply=call(b,'memory_write',revised);assert not reply['isError']
        assert call(b,'memory_read',dict(memory_id=first['memory_id']))['isError']
        assert not call(b,'memory_context',{})['isError']
    finally:b.close()


def test_foreign_id_and_read_only_grant(lab,tmp_path):
    from dataclasses import replace
    b=Broker(replace(lab[1],operations=frozenset({'read','context'})),tmp_path/'read.sock')
    try:
        assert call(b,'memory_write',statement())['isError']
        foreign=json.loads(call(b,'memory_read',dict(memory_id='f'*32))['content'][0]['text'])
        assert foreign=={'error':'not_found','field':'memory_id','hint':'no current memory of this project has this id; search again'}
        assert {t['name'] for t in b.tools()}=={'memory_read','memory_context'}
        b.revoked.set()
        response,_=b.rpc(dict(jsonrpc='2.0',id=4,method='tools/list'),True)
        assert response['error']['code']==-32001
    finally:b.close()


def test_revocation_before_write_receipt_fails_closed(lab,tmp_path,monkeypatch):
    b=broker(lab,tmp_path);original=b.integration.consolidate_record
    def revoke(*args,**kw):
        result=original(*args,**kw);b.revoked.set();return result
    monkeypatch.setattr(b.integration,'consolidate_record',revoke)
    try:
        assert call(b,'memory_write',statement())['isError']
        assert len(lab[0].state())==1  # failure after commit is not a rollback
    finally:b.close()


@pytest.mark.parametrize('raw',[b'{"a":1,"a":2}',b'{"a":NaN}',b'[]garbage',b'\xff',b'x'*65537])
def test_strict_bounded_transport(raw):
    with pytest.raises((ValueError,UnicodeError)):parse(raw)


def test_actual_sandbox_hides_canonical_paths_proc_and_inherited_fd(lab,tmp_path):
    brain,grant=lab
    canary='SECRET_SYNTHETIC_CANARY_764189'
    brain.remember(canary);secret=tmp_path/'backup-secret';secret.write_text(canary)
    db=brain.path/'.urdyn/memory.db';fd=os.open(db,os.O_RDONLY);os.set_inheritable(fd,True)
    code='''import os,json,subprocess,stat
paths=json.loads(os.environ.get("ABSENT","[]"))
'''+f'paths={json.dumps([str(db),str(secret),str(tmp_path),"/proc/"+str(os.getpid())+"/root"+str(db)])}\n'+'''
found=[]
for p in paths:
 try:
  with open(p,"rb") as f:found.append(f.read(100000))
 except (OSError,IsADirectoryError):pass
assert not found
for name in os.listdir('/proc/self/fd'):
 if int(name)<=2:continue
 try:
  if stat.S_ISREG(os.fstat(int(name)).st_mode):
   assert b'SECRET_SYNTHETIC_CANARY_764189' not in os.pread(int(name),100000,0)
 except OSError:pass
assert len([p for p in os.listdir("/proc") if p.isdecimal()])<20
print(json.dumps({"hidden":True,"uid":os.getuid()}))
'''
    try:
        with Session(grant) as session:
            result=session.run(['/usr/bin/python3','-B','-c',code])
            assert result.returncode==0,result.stderr
            assert json.loads(result.stdout)['hidden']
    finally:os.close(fd)


def test_core_api_cannot_bypass_filesystem_confinement(lab):
    brain,grant=lab
    brain.remember('SYNTHETIC_PRIVATE_CORE_RECORD')
    code=f'''from urdyn import Urdyn,UrdynError
try:
 Urdyn.open({str(brain.path)!r}).query('PRIVATE')
except UrdynError:
 print('CORE_BYPASS_REFUSED')
else:
 raise RuntimeError('Core bypass succeeded')
'''
    with Session(grant) as session:
        result=session.run(['/usr/bin/python3','-B','-c',code])
        assert result.returncode==0 and result.stdout.strip()=='CORE_BYPASS_REFUSED',result.stderr


def test_wrong_brain_identity_refuses_broker_start(lab,tmp_path):
    from dataclasses import replace
    from urdyn import BrainRoutingError
    with pytest.raises(BrainRoutingError):Broker(replace(lab[1],brain_id='f'*32),tmp_path/'wrong.sock')


def test_process_mounts_cannot_include_protected_data(lab):
    with Session(lab[1]) as session:
        with pytest.raises(ValueError):session.command(['/bin/true'],executable=lab[0].path/'.urdyn/memory.db')


def test_second_consumer_cannot_revise_first_consumers_claim(lab,tmp_path):
    from dataclasses import replace
    a=broker(lab,tmp_path)
    try:mid=json.loads(call(a,'memory_write',statement())['content'][0]['text'])['memory_id']
    finally:a.close()
    b=Broker(replace(lab[1],principal='session-B'),tmp_path/'b.sock')
    try:
        assert not call(b,'memory_read',dict(memory_id=mid))['isError']
        changed=statement(expected_revision=mid);changed['value']='Replace another principal claim'
        assert call(b,'memory_write',changed)['isError']
        assert lab[0].get_memory(mid) is not None
        assert len(lab[0].state())==1
    finally:b.close()


def test_generated_codex_config_approves_only_granted_bridge_tools(lab,tmp_path,monkeypatch):
    import tomllib
    from dataclasses import replace
    from urdyn.system.bridge_launch import configure_client
    # This test generates configuration without starting a provider client.
    codex = tmp_path / 'codex'
    codex.touch(mode=0o700)
    monkeypatch.setenv('PATH', str(tmp_path))
    monkeypatch.setenv('HOME', str(tmp_path / 'host-home'))
    with Session(replace(lab[1],operations=frozenset({'context'}))) as session:
        _, executable, credentials = configure_client(session,'codex')
        assert executable == codex and credentials == []
        data=tomllib.loads((session.home/'.codex/config.toml').read_text())
        assert set(data['mcp_servers'])=={'urdyn'}
        assert data['mcp_servers']['urdyn']['tools']=={'memory_context':{'approval_mode':'approve'}}
        assert data['mcp_servers']['urdyn']['env']['PYTHONPATH']=='/opt/urdyn'


def test_refused_launch_closes_owned_endpoint(lab):
    with Session(lab[1]) as session:
        with pytest.raises(ValueError):session.run(['/bin/true'],executable=lab[0].path/'.urdyn/memory.db')
    assert session.broker.listener.fileno()==-1


def test_same_uid_unrelated_process_cannot_use_session_socket(lab):
    with Session(lab[1]) as session:
        result=[]
        thread=threading.Thread(target=lambda:result.append(session.run(['/bin/sleep','1.5'])))
        thread.start()
        for _ in range(100):
            if session.broker.leader is not None:break
            time.sleep(.01)
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as channel:
            channel.settimeout(2);channel.connect(str(session.broker.endpoint))
            try:
                channel.sendall(b'{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}\n')
                reply=channel.recv(1024)
            except (BrokenPipeError,ConnectionResetError):reply=b''
            assert not reply
        thread.join(timeout=5);assert not thread.is_alive() and result[0].returncode==0
        assert session.broker.peer_rejections==1 and session.broker.accepted==0
        assert not session.broker.audit


@pytest.mark.parametrize(('profile','contract'), [
    ('union', 'urdyn-project-context-experimental-v1'),
    ('integrated_value', 'urdyn-project-context-compact-v1'),
])
def test_real_stdio_proxy_through_confined_process(lab,profile,contract):
    from dataclasses import replace
    messages=[dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-06-18')),
              dict(jsonrpc='2.0',method='notifications/initialized'),
              dict(jsonrpc='2.0',id=2,method='tools/call',params=dict(name='memory_write',arguments=statement())),
              dict(jsonrpc='2.0',id=3,method='tools/call',params=dict(name='memory_context',arguments={})),
              dict(jsonrpc='2.0',id=4,method='tools/call',
                   params=dict(name='memory_search',arguments=dict(text='bounded local transport')))]
    with Session(replace(lab[1],retrieval_profile=profile)) as session:
        result=session.run(['/usr/bin/python3','-B','-m','urdyn.system.bridge_proxy'],input=''.join(json.dumps(m)+'\n' for m in messages))
        assert result.returncode==0,result.stderr
        replies=[json.loads(l) for l in result.stdout.splitlines()]
        assert len(replies)==4 and all(not reply['result']['isError'] for reply in replies[1:]),replies
        for reply in replies[2:]:
            context=json.loads(reply['result']['content'][0]['text'])
            assert context['contract_version']==contract
            assert context['items'][0]['value']==statement()['value']
