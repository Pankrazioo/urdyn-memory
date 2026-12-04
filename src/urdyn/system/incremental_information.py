"""Opt-in natural orchestration with deferred token work, never background services."""
from .natural_information import NaturalInformation,interpret
from copy import copy


class IncrementalInformation(NaturalInformation):
    @staticmethod
    def _interpret(question,*,typed=False):
        return interpret(question,typed=typed,strict_subject=True)

    def __init__(self,board,operational=None,*,semantic_candidates=True,declared_relations=True,progressive=True):
        super().__init__(board,operational,declared_relations=declared_relations)
        if type(semantic_candidates) is not bool:raise ValueError('boolean semantic mode required')
        if type(progressive) is not bool:raise ValueError('boolean progressive mode required')
        self.progressive=progressive
        self.semantic_candidates=semantic_candidates
        self.token=board.token_index(operational=operational)
        self.semantic_diagnostics=[]

    def _token_state(self,principal,brain,memory_id):
        # Catalog extraction must not rehash every vector or invoke the encoder.
        return dict(state='not_inspected',coverage='not_verified',inspection='explicit TokenIndex.state required')

    def _publish_catalog(self,h,memory_id,view):
        return self.neural._episode_index(h).publish_natural_catalog(memory_id,view['canonical_sha256'],view,schedule_token=True)

    def acquire_text(self,principal,brain,text,*,evidence_ids=()):
        receipt=super().acquire_text(principal,brain,text,evidence_ids=evidence_ids)
        if 'token_job' not in receipt:receipt['token_job']=dict(state='pending_reconciliation',coverage='not_verified')
        self.board._open(principal,brain,'read')
        return receipt

    def _lexical_ids(self,principal,brain,probe,limit):
        # Core.query can refresh the legacy semantic index synchronously.
        # This profile uses Core's lexical recall plus already-published tokens.
        h=self.board._open(principal,brain,'read')
        return [m.memory_id for m in h.recall(probe,limit=limit)
                if m.kind!='lesson' or m.epistemic_state=='verified']

    def _retrieve_ids(self,principal,brain,probe,limit):
        ids=self._lexical_ids(principal,brain,probe,limit)
        if self.semantic_candidates:
            result=self.token.search(principal,brain,probe,kind='memory',limit=limit)
            self.semantic_diagnostics.append({k:v for k,v in result.items() if k!='matches'})
            ids=list(dict.fromkeys(ids+[item['memory_id'] for item in result['matches']]))
        return ids[:limit]

    def ask(self,principal,brain,question,*,limit=16,budget=4000,typed=True):
        # Per-call copies keep diagnostics/stage flags out of concurrent requests.
        active=copy(self);active.semantic_diagnostics=[]
        stage='disabled' if not self.semantic_candidates else 'eager'
        if self.progressive and self.semantic_candidates:
            active.semantic_candidates=False
            result=NaturalInformation.ask(active,principal,brain,question,limit=limit,budget=budget,typed=typed)
            if result['status'] in ('candidate_coverage_unverified','question_interpretation_unavailable'):
                stage='skipped_after_literal_coverage' if result['status']=='candidate_coverage_unverified' else 'skipped_uninterpreted_question'
            else:
                active=copy(self);active.semantic_diagnostics=[]
                result=NaturalInformation.ask(active,principal,brain,question,limit=limit,budget=budget,typed=typed)
                stage='fallback_after_lexical_plan'
        else:result=NaturalInformation.ask(active,principal,brain,question,limit=limit,budget=budget,typed=typed)
        result.update(token_retrieval=active.semantic_diagnostics,semantic_stage=stage,
                      indexing='cooperative; pending work never implies complete coverage',
                      retrieval_exhaustiveness='not_assessed',legacy_refresh='not invoked; lexical recall plus prepared token index',profile='incremental-information-v1')
        return result
