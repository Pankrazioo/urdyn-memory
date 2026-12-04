"""Build the frozen two-Brain scenario through public canonical APIs only."""
from pathlib import Path
import json
from urdyn import Urdyn
DATA=json.loads((Path(__file__).parent/'data/general_query_v1.json').read_text())

def build_brain(path,key):
    cx=Urdyn.create(path,'general');entries=DATA['brains'][key]['entries'];byid={e['id']:e for e in entries};ids={}
    old=byid['old_environment'];ids['old_environment']=cx.remember(old['text'],kind=old['kind']).memory_id
    validation=cx.add_evidence('Synthetic rollback check completed.',kind='test_result')
    for e in entries:
        if e['id']=='old_environment':continue
        ev=[]
        if e.get('source'):
            file=path/e['source'];file.write_text(DATA['source_versions'][0]);ev=[cx.seed([e['source']])[0].evidence]
        if e['kind']=='lesson':
            m=cx.learn(e['text'],verified=e['state']=='verified',supporting_evidence=[validation] if e['state']=='verified' else [])
        else:
            m=cx.remember(e['text'],kind=e['kind'],epistemic_state=e['state'],evidence=ev,
                          supersedes=ids['old_environment'] if e['id']=='environment' else None)
        ids[e['id']]=m.memory_id
        if e['id']=='lesson':cx.promote(m,name='Argo safe migration',purpose='Prevent partial Argo migration updates',steps=['Read the checklist'],conditions=['Operator confirms maintenance window'])
        if ev:
            (path/e['source']).write_text(DATA['source_versions'][1]);cx.seed([e['source']])
    mem={m.memory_id:m for m in cx.timeline()}
    for a,b in DATA['conflicts']:cx.record_conflict(mem[ids[a]],mem[ids[b]])
    return cx,ids
