"""Bounded optional rank features; host signals never authorize a passage."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib,json,math
from urdyn._documents import DocumentError
from .document_rank_features import assemble

POLICY='p3-rank-v1'


@dataclass(frozen=True)
class RankModel:
    weights:tuple
    mean:tuple
    scale:tuple
    axes:tuple
    threshold:float
    method:str
    provider:str
    model_id:str
    normalization:str
    sha256:str
    kind:str
    feature_profile:str
    feature_count:int
    trees:tuple
    initial:float
    rate:float
    base_column:int | None
    residual_cap:float | None
    score_gap:float | None
    cross_encoder:dict | None


@dataclass(frozen=True)
class RankSignals:
    query_sha256:str
    references:tuple
    matrix:tuple
    coverage:tuple
    pairwise:tuple
    model_sha256:str


@lru_cache(maxsize=1)
def load_model():
    raw=Path(__file__).with_name('document_rank_model.json').read_bytes()
    d=json.loads(raw)
    profile=d.get('feature_profile','projected');kind=d.get('kind','logistic')
    if profile not in ('projected','invariant','legacy_augmented','prior','local_prior') or kind not in ('logistic','histogram_gbdt'):
        raise ValueError('unknown document rank model')
    axes=tuple(tuple(row) for row in d['axes'])
    if len(axes) not in (0,16) or any(len(row)!=384 or any(not math.isfinite(x) for x in row) for row in axes):
        raise ValueError('invalid document rank axes')
    count=21 if profile=='invariant' else 21+3*len(axes)+(16 if profile=='legacy_augmented' else 4 if profile=='local_prior' else 1 if profile=='prior' else 0)
    cross=d.get('cross_encoder')
    if cross:
        from .document_reranker import MODEL_SHA256,TOKENIZER_SHA256
        if cross.get('model_sha256')!=MODEL_SHA256 or cross.get('tokenizer_sha256')!=TOKENIZER_SHA256 or cross.get('quota') not in (8,16,32) or cross.get('max_tokens')!=256:
            raise ValueError('invalid document reranker recipe')
        if cross.get('window') is not None:raise ValueError('unqualified reranker window recipe')
        count+=7
    weights=tuple(d.get('weights',()));mean=tuple(d.get('mean',()));scale=tuple(d.get('scale',()))
    trees=()
    def tree(node,depth=0):
        if depth>6:raise ValueError('document rank tree exceeds depth bound')
        if 'value' in node:
            if not math.isfinite(node['value']):raise ValueError('invalid document rank leaf')
            return (None,float(node['value']))
        feature=node['feature'];threshold=node['threshold']
        if type(feature) is not int or not 0<=feature<count or not math.isfinite(threshold):
            raise ValueError('invalid document rank split')
        return (feature,float(threshold),tree(node['left'],depth+1),tree(node['right'],depth+1))
    if kind=='logistic':
        if len(weights)!=count+1 or len(mean)!=count or len(scale)!=count:
            raise ValueError('invalid document rank dimensions')
        if any(not math.isfinite(x) for seq in (weights,mean,scale) for x in seq) or any(x<=0 for x in scale):
            raise ValueError('invalid document rank values')
    else:
        if not 1<=len(d['trees'])<=256:raise ValueError('invalid document rank tree count')
        trees=tuple(tree(t) for t in d['trees'])
    initial=d.get('initial',0.);rate=d.get('rate',1.);base_column=d.get('base_column');cap=d.get('residual_cap')
    if not math.isfinite(initial) or not math.isfinite(rate) or not 0<rate<=1:
        raise ValueError('invalid document rank score scale')
    if base_column is not None and (type(base_column) is not int or not 0<=base_column<count):
        raise ValueError('invalid document rank prior column')
    if cap is not None and (not math.isfinite(cap) or cap<=0):raise ValueError('invalid document rank residual cap')
    gap=d.get('score_gap')
    if gap is not None and (not math.isfinite(gap) or not 0<gap<=1):raise ValueError('invalid document rank score band')
    if not 0<d['threshold']<1 or d['method'] not in ('greedy','knapsack','coverage','mmr','graph'):
        raise ValueError('invalid document rank selection configuration')
    return RankModel(weights,mean,scale,axes,d['threshold'],d['method'],d['provider'],d['model_id'],d['normalization'],
        hashlib.sha256(raw).hexdigest(),kind,profile,count,trees,float(initial),float(rate),base_column,cap,gap,cross)



def layout(passages):
    groups=tuple((p.reference.source_id,p.reference.evidence_id) for p in passages)
    headers={}
    for i,p in enumerate(passages):
        if p.text.lstrip().startswith('#'):headers.setdefault(groups[i],[]).append(i)
    parents=[]
    for i,p in enumerate(passages):
        prior=[j for j in headers.get(groups[i],()) if passages[j].reference.chunk_index<=p.reference.chunk_index]
        parents.append(max(prior,key=lambda j:passages[j].reference.chunk_index) if prior else None)
    return groups,tuple(parents),tuple(p.key for p in passages)


def materialize(handle,task,passages,*,reranker_factory=None):
    """Infer outside lifecycle/SQLite holds, then composer revalidates canon.

    One atomic derived-index read supplies representation and vector bytes.
    Missing/incompatible optional features cause an explicit v1 fallback in the
    composer. Never reuse a different model's coordinate projection.
    """
    model=load_model()
    if len(passages)>256 or any(p.reference.brain_id!=handle.urdyn_id for p in passages):
        raise DocumentError('invalid_reference','Wrong Brain or oversized rank pool')
    query_hash=hashlib.sha256(task.encode()).hexdigest()
    if not passages:return RankSignals(query_hash,(),(),(),(),model.sha256),{'status':'empty_pool'}
    try:
        from urdyn import _semantic as semantic
        from urdyn._semantic_store import SemanticIndexStore
        store=SemanticIndexStore.open_if_exists(handle._semantic_db_path)
        if store is None:return None,{'status':'unavailable','reason':'index_absent'}
        with store:
            meta=store.meta()
            if meta is None or meta.status!='ready':return None,{'status':'unavailable','reason':'index_not_ready'}
            if (meta.provider,meta.model_id,meta.normalization)!=(model.provider,model.model_id,model.normalization):
                return None,{'status':'unavailable','reason':'rank_representation_mismatch'}
            blobs=dict(store.all_vectors('source_chunk'))
        if any(p.reference.chunk_id not in blobs for p in passages):
            return None,{'status':'unavailable','reason':'rank_vectors_missing'}
        encoder=handle._semantic_model_for_index(meta,semantic)
        if encoder is None:return None,{'status':'unavailable','reason':'encoder_unavailable'}
        # No lifecycle hold and no open database connection during inference.
        view=getattr(encoder,'for_queries',None)
        query=semantic.embed(view() if callable(view) else encoder,[task])
        groups,parents,keys=layout(passages)
        numeric=semantic.document_rank_projection(query,[blobs[p.reference.chunk_id] for p in passages],meta.dimensions,
            model.axes,groups,parents,keys,include_pairs=model.method in ('mmr','graph'))
        matrix,coverage=assemble(task,passages,numeric,profile=model.feature_profile)
        if model.cross_encoder:
            try:reranker=reranker_factory() if callable(reranker_factory) else None
            except Exception as exc:return None,{'status':'unavailable','reason':'reranker_assets_unavailable','detail':type(exc).__name__}
            if reranker is None:return None,{'status':'unavailable','reason':'reranker_not_configured'}
            from .document_reranker import candidate_indices,append_features
            indices=candidate_indices(task,passages,numeric['cosine'],model.cross_encoder['quota'])
            values=reranker.score(task,[passages[i].text for i in indices])
            matrix=append_features(matrix,indices,values)
        return RankSignals(query_hash,tuple(p.reference for p in passages),tuple(tuple(r) for r in matrix),
            tuple(coverage),numeric['pairwise'],model.sha256),{'status':'ready','model_sha256':model.sha256,
            'representation':meta.provider,'inference':'offline; outside lifecycle and SQLite holds',
            'applicability':'statistical retrieval signal, not canonical supersession or authorization'}
    except Exception as exc:
        return None,{'status':'unavailable','reason':'rank_features_failed','detail':type(exc).__name__}


def select_ranked(task,passages,brain,budget,signals):
    from .document_rank_packing import pack
    model=load_model()
    if type(budget) is not int or not 1<=budget<=16000 or len(passages)>256:
        raise ValueError('invalid document rank budget/pool')
    if len({p.reference for p in passages})!=len(passages) or any(p.reference.brain_id!=brain for p in passages):
        raise DocumentError('invalid_reference','Duplicate or wrong-Brain rank candidates')
    if not isinstance(signals,RankSignals) or signals.query_sha256!=hashlib.sha256(task.encode()).hexdigest() or signals.references!=tuple(p.reference for p in passages) or signals.model_sha256!=model.sha256:
        raise DocumentError('invalid_reference','Rank signals do not match query/canonical candidates/model')
    if len(signals.matrix)!=len(passages) or len(signals.coverage)!=len(passages):
        raise DocumentError('invalid_reference','Rank signal dimensions mismatch')
    if any(not math.isfinite(x) or not -1e-8<=x<=1+1e-8 for x in signals.coverage):
        raise DocumentError('invalid_reference','Invalid query coverage features')
    if signals.pairwise and (len(signals.pairwise)!=len(passages) or any(
            len(row)!=len(passages) or any(not math.isfinite(x) or abs(x)>1.00001 for x in row)
            for row in signals.pairwise)):
        raise DocumentError('invalid_reference','Invalid passage relation features')
    probabilities=[]
    for row in signals.matrix:
        if len(row)!=model.feature_count or any(not math.isfinite(x) for x in row):
            raise DocumentError('invalid_reference','Nonfinite or malformed rank signals')
        if model.kind=='logistic':
            value=model.weights[0]+sum(w*(x-m)/s for w,x,m,s in zip(model.weights[1:],row,model.mean,model.scale))
        else:
            residual=0.
            for root in model.trees:
                node=root
                while node[0] is not None:node=node[2] if row[node[0]]<=node[1] else node[3]
                residual+=model.rate*node[1]
            if model.residual_cap is not None:residual=max(-model.residual_cap,min(model.residual_cap,residual))
            value=(row[model.base_column] if model.base_column is not None else model.initial)+residual
        probabilities.append(1/(1+math.exp(-max(-30,min(30,value)))))
    threshold=max(model.threshold,max(probabilities,default=0)-model.score_gap) if model.score_gap is not None else model.threshold
    return pack(passages,brain,budget,probabilities,signals.coverage,method=model.method,
        threshold=threshold,pairwise=signals.pairwise or None)
