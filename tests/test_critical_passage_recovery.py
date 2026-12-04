"""New opt-in coverage: canonical contrast, boundaries, guards and live gates."""
from dataclasses import replace
import pytest
from urdyn import DocumentReference,DocumentError
from urdyn.system import AccessDenied
from urdyn.system.document_candidates import Passage
from urdyn.system.passage_policy import select,encode
from test_document_policy_v2 import setup

POLICY='p2-critical-coverage-v1'
QUERY='Describe when the kestrel hatch can be opened.'
ALLOW='The kestrel hatch can open once chamber pressure equals ambient pressure.'
DENY='Opening the kestrel hatch while pressurized is prohibited.'


def passage(text,index,*,source='a',evidence='b',rank=1,score=.5,incumbent=False):
    ref=DocumentReference('brain',source*32,evidence*32,evidence*32,'f'*64,
        chunk_id=f'{evidence*32}#{index}',chunk_index=index,chunk_count=20,start=index*1000,end=index*1000+len(text))
    return Passage(ref,'manual.md',text,('lexical','semantic'),index,
        legacy_sufficient=incumbent,ranks=(('lexical',rank),('semantic',rank)),scores=(('semantic',score),))


def pool():
    return (passage('Kestrel hatch brochures list hinge colours.',1,rank=2,score=.674),
        passage(ALLOW,2,score=.735502243,incumbent=True),
        passage(DENY,3,rank=3,score=.511618614))


def test_ranker_loss_recovered_as_two_distinct_canonical_children():
    ps=pool();old=select(QUERY,ps,'brain',4000,policy_id='p2-hybrid-v1')
    assert not old.selected
    new=select(QUERY,ps,'brain',4000,policy_id=POLICY)
    assert [p.text for p in new.selected]==[ALLOW,DENY]
    assert all(p.reference in {x.reference for x in ps} for p in new.selected)
    assert new.context['factual_admission'] is False
    assert new.context['informational_completeness']=='not_assessed'


@pytest.mark.parametrize('budget',[1,188,700,900,1200,2000,4000,16000])
def test_additive_preservation_and_exact_budget_boundaries(budget):
    ps=(*pool(),passage('Kestrel hatch opening requires a checklist.',7,score=.95,rank=1))
    old=select(QUERY,ps,'brain',budget,policy_id='p2-hybrid-v1')
    new=select(QUERY,ps,'brain',budget,policy_id=POLICY)
    assert set(old.selected)<=set(new.selected)
    assert new.selected[:len(old.selected)]==old.selected
    assert new.used<=budget
    assert new.used==(len(encode(new.context)) if new.context is not None else 0)


def test_exact_full_context_cost_accepts_boundary_only():
    ps=pool();new=select(QUERY,ps,'brain',4000,policy_id=POLICY)
    exact=select(QUERY,ps,'brain',new.used,policy_id=POLICY)
    under=select(QUERY,ps,'brain',new.used-1,policy_id=POLICY)
    assert exact.selected==new.selected
    assert len(under.selected)==1


@pytest.mark.parametrize('change',[
    dict(source='c'),dict(evidence='c'),dict(index=8),
])
def test_neighbor_never_crosses_source_observation_or_one_hop(change):
    seed=pool()[1];fields=dict(text=DENY,index=3,rank=3,score=.01);fields.update(change)
    other=passage(**fields)
    new=select(QUERY,(seed,other),'brain',4000,policy_id=POLICY)
    assert seed in new.selected and other not in new.selected


@pytest.mark.parametrize('text',[
 'Kestrel hatch posters may be displayed in the foyer.',
 'A fictional example says the kestrel hatch can open under pressure.',
 'The kestrel hatch can open in the museum replica.',
 'Kestrel hatch souvenirs may be sold after hours.',
 'Can the kestrel hatch be opened under pressure?',
])
def test_added_neighbors_do_not_rescue_artifacts_examples_or_questions(text):
    seed=pool()[1];other=passage(text,3,rank=3,score=.01)
    old=select(QUERY,(seed,other),'brain',4000,policy_id='p2-hybrid-v1')
    new=select(QUERY,(seed,other),'brain',4000,policy_id=POLICY)
    if other not in old.selected:assert other not in new.selected


def test_short_whole_chunk_does_not_lose_valid_rule_next_to_catalogue():
    text='Kestrel hatch posters may be displayed. '+ALLOW
    p=passage(text,0,rank=1,score=.01,incumbent=True)
    assert p in select(QUERY,(p,),'brain',4000,policy_id=POLICY).selected


@pytest.mark.parametrize('query',[
 'When was the kestrel hatch certificate signed?',
 'When does the kestrel hatch permit expire?',
 'What is the kestrel hatch serial code?',
 'State the kestrel hatch pressure limits.',
 'Where is the kestrel hatch?',
])
def test_nonoperational_and_numeric_queries_keep_v1_exact(query):
    assert select(query,pool(),'brain',4000,policy_id=POLICY)==select(query,pool(),'brain',4000,policy_id='p2-hybrid-v1')


def test_same_text_at_distinct_occurrences_is_not_merged():
    ps=(pool()[1],passage(ALLOW,3,rank=3,score=.01))
    new=select(QUERY,ps,'brain',4000,policy_id=POLICY)
    assert len(new.selected)==2 and new.selected[0].reference!=new.selected[1].reference


def test_lexical_only_rejected_incumbent_is_not_mistaken_for_dual_evidence():
    p=replace(pool()[1],ranks=(('lexical',1),),scores=())
    old=select(QUERY,(p,),'brain',4000,policy_id='p2-hybrid-v1')
    assert not old.selected
    assert not select(QUERY,(p,),'brain',4000,policy_id=POLICY).selected


@pytest.mark.parametrize('mode',['revoked','superseded','forged'])
def test_new_policy_uses_live_authorization_and_canonical_resolution(tmp_path,monkeypatch,mode):
    b,board=setup(tmp_path)
    query='When can the Crane brake be bypassed?'
    observer=None
    if mode=='revoked':
        observer=lambda _:setattr(board.security,'authorize',lambda *a:False)
        expected=AccessDenied
    elif mode=='superseded':
        def observer(_):
            (b.path/'record.md').write_text('Crane brake replacement rule.');b.seed(['record.md'])
        expected=DocumentError
    else:
        # Controlled dual-channel scores exercise emission; this lexical-only
        # fixture otherwise abstains before any forged text can be selected.
        original=board.brain_adapter.document_candidates
        def forged(*a,**kw):
            handle,ps=original(*a,**kw)
            return handle,replace(ps,passages=tuple(replace(p,text=p.text+' forged',
                scores=(('semantic',.95),),ranks=(('lexical',1),('semantic',1))) for p in ps.passages))
        monkeypatch.setattr(board.brain_adapter,'document_candidates',forged)
        expected=DocumentError
    with pytest.raises(expected):board.document_context_v2('reader','a',query,policy_id=POLICY,observer=observer)
