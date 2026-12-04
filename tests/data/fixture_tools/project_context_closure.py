"""Reproduce the installed development comparison using only synthetic inputs."""
import argparse
import hashlib
import inspect
import json
from pathlib import Path
import time
from unittest.mock import patch

from urdyn import Urdyn
from urdyn._relevance import is_relevant, tokens
from urdyn.system import IntegrationAdapter, retrieval_navigation
from urdyn.system.adapters import SemanticEngine
from urdyn.system.bridge import Grant
from urdyn.system.bridge_launch import Session
from urdyn.system.neural import NeuralMemory
from urdyn.system.operational import encoded


def run(root, fixture, profile, budget):
    root.mkdir(exist_ok=False)
    brain = Urdyn.create(root/'Brain', 'general')
    if profile != 'lexical':
        brain.semantic_setup()
    put = IntegrationAdapter.consolidate_record
    project_context = IntegrationAdapter.project_context
    compose = retrieval_navigation.compose
    navigate = NeuralMemory.navigate
    semantic = SemanticEngine.project_candidates
    labels = {}
    readiness = {}
    results = []
    trace = {}

    def record_context(adapter, principal, request, operational):
        # The frozen broker fixes 32768 internally. Apply an identical native
        # budget at Integration on both builds, keeping the MCP path intact.
        return project_context(adapter, principal, dict(request, budget=budget), operational)

    def record_semantic(*args, **kwargs):
        scores, state = semantic(*args, **kwargs)
        trace['semantic'] = sorted(labels[mid] for mid in scores)
        return scores, state

    def record_walk(*args, **kwargs):
        walk = navigate(*args, **kwargs)
        trace.setdefault('reached', set()).update(labels[node['neuron_id']] for node in walk['nodes'])
        return walk

    def record_compose(neural, principal, alias, mapped, task, associated, scores, important, mode):
        selected, edges, details = compose(neural, principal, alias, mapped, task, associated, scores, important, mode)
        literal = {mid for mid, (_, item) in mapped.items() if is_relevant(frozenset(tokens(task)), encoded(item['value']))}
        stages = dict(pool=mapped, candidates=details.get('_direct', literal | associated | scores.keys()),
                      roots=details['_seeds'], selected=selected, eligible_edges=[
                          mid for mid, (_, item) in mapped.items() if any(
                              link['certainty']=='declared' and link['target'] in mapped
                              for link in item['organization']['relations']) or
                              any(target in mapped for target in item['support_ids'])])
        trace.update({stage: sorted(labels[mid] for mid in ids) for stage, ids in stages.items()})
        return selected, edges, details

    def grant(project):
        extra = {}
        if 'context_format' in inspect.signature(Grant).parameters:
            extra['context_budget'] = budget
            if profile == 'lexical':
                extra['context_format'] = 'compact'
        return Grant(brain.path, brain.urdyn_id, root/'derived', 'bench-reader', 'owner',
                     'project:closure', project, retrieval_profile=profile, **extra)

    for project, case in fixture.items():
        with Session(grant(project)) as session:
            board = session.broker.board
            board.security.authorize = lambda p,b,o: p=='owner' or p=='bench-reader' and b=='bound' and o=='read'
            records = {}
            for entry in case['records']:
                key = entry['key']
                evidence = brain.add_evidence('Synthetic closure fixture ' + key, kind='user_statement')
                org = dict(project=project, role=entry['role'], event_time=entry.get('event_time'),
                           relations=[dict(kind=kind, target=records[target],certainty='declared')
                                      for kind,target in entry.get('links',())])
                request = dict(brain='bound', owner='owner', key=key, category='activity',
                               value=entry['text'], origin='declared', evidence_ids=[evidence.evidence_id],
                               expected_revision=records.get(key), conditions=entry.get('conditions',()),
                               organization=org)
                mid = put(session.broker.integration, 'owner', request, session.broker.operational)['memory_id']
                records[key] = mid
                label = key + '/' + entry['version'] if 'version' in entry else key
                labels[mid] = f'{project}:{label}'
                assert brain.get_memory(mid).evidence_ids == (evidence.evidence_id,)
            if profile != 'lexical':
                page = board.prepare_project_semantics('owner','bound','owner','project:closure',project,
                                                       session.broker.operational,value_windows=True)
                readiness[project] = [row['state'] for row in page['processed']]
                assert readiness[project] and all(state=='ready' for state in readiness[project])

    for project, case in fixture.items():
        for query in case['queries']:
            trace.clear()
            with (patch.object(IntegrationAdapter, 'project_context', record_context),
                  patch.object(retrieval_navigation, 'compose', record_compose),
                  patch.object(NeuralMemory, 'navigate', record_walk),
                  patch.object(SemanticEngine, 'project_candidates', record_semantic),
                  Session(grant(project)) as session):
                lines = [
                    dict(jsonrpc='2.0', id=1, method='initialize', params=dict(protocolVersion='2025-06-18')),
                    dict(jsonrpc='2.0', method='notifications/initialized'),
                    dict(jsonrpc='2.0', id=2, method='tools/call',
                         params=dict(name='memory_search',arguments=dict(text=query['task']))),
                ]
                start = time.perf_counter()
                response = session.run(['/usr/bin/python3','-B','-m','urdyn.system.bridge_proxy'],
                                       input=''.join(json.dumps(line)+'\n' for line in lines))
                elapsed = time.perf_counter() - start
                assert response.returncode == 0, response.stderr
                wire = json.loads(response.stdout.splitlines()[1])['result']
                assert not wire['isError'], wire
                packet = json.loads(wire['content'][0]['text'])
                assert packet['used'] == len(encoded(packet)) <= budget
                assert packet['sufficiency'] == 'not_verified' and not packet['factual_admission']
                expected = {f'{project}:{key}' for key in query['expected']}
                actual = {labels[item['memory_id']] for item in packet['items']}
                assert all(label.startswith(f'{project}:') and label!='Relay:timeout' for label in actual)
                for item in packet['items']:
                    canonical = brain.get_memory(item['memory_id'])
                    record = json.loads(canonical.content)
                    assert item['value']==record['value'] and item['version']==record['version']
                    assert item['conditions'] == record['conditions'] if 'conditions' in item else not record['conditions']
                    assert item.get('event_time')==record['organization'].get('event_time')
                    assert item['evidence_ids']==list(canonical.evidence_ids)
                    if record['conditions']:
                        assert item['unresolved_conditions']==record['conditions']
                trace['reached'] = sorted(trace.get('reached', ()))
                results.append(dict(id=query['id'], expected=sorted(expected), delivered=sorted(actual),
                                    omissions=sorted(expected-actual), extra=sorted(actual-expected),
                                    task_status=packet['task_status'], incomplete=packet['context_insufficient'],
                                    contract=packet['contract_version'], used=packet['used'], elapsed_s=elapsed,
                                    trace=dict(trace), audit=session.broker.audit,
                                    semantic=packet.get('semantic_retrieval'),
                                    navigation=packet.get('navigation_retrieval')))
    summary = dict(queries=len(results), relevant=sum(len(q['expected']) for q in results),
                   tp=sum(len(q['expected'])-len(q['omissions']) for q in results),
                   fp=sum(len(q['extra']) for q in results), fn=sum(len(q['omissions']) for q in results),
                   empty_expected=sum(not q['expected'] for q in results),
                   empty_delivered_on_empty=sum(not q['expected'] and not q['delivered'] for q in results))
    return dict(budget=budget, profile=profile, readiness=readiness, results=results, summary=summary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--profile', choices=('integrated_value','lexical'), required=True)
    args = parser.parse_args()
    fixture = Path(__file__).resolve().parents[1]/'project-context-closure.json'
    data = fixture.read_bytes()
    report = run(args.root, json.loads(data), args.profile, 4000)
    report['fixture_sha256'] = hashlib.sha256(data).hexdigest()
    with (args.root/'RESULTS.json').open('x') as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report['summary']))


if __name__ == '__main__':
    main()
