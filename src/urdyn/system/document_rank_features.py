"""Language-independent observable retrieval features; no modal/exception lexicon."""
import math,re,statistics
from collections import Counter


def words(text):return set(re.findall(r"[^\W_]+",text.casefold(),re.UNICODE))

def grams(text):
    text=' '.join(re.findall(r"[^\W_]+",text.casefold(),re.UNICODE))
    return {text[i:i+4] for i in range(max(0,len(text)-3))}


def lexical(query,passages):
    qt=words(query);qg=grams(query);ts=[words(p.text) for p in passages];gs=[grams(p.text) for p in passages];n=len(passages)
    df=Counter(t for s in ts for t in s);dg=Counter(t for s in gs for t in s)
    weights={t:1+math.log((n+1)/(df[t]+1)) for t in qt if df[t]}
    gw={t:1+math.log((n+1)/(dg[t]+1)) for t in qg if dg[t]}
    denom=sum(weights.values()) or 1;gdenom=sum(gw.values()) or 1
    median=statistics.median(weights.values()) if weights else 0
    rare={t:w for t,w in weights.items() if w>=median};rare_denom=sum(rare.values()) or 1
    rows=[];coverage=[]
    for p,t,g in zip(passages,ts,gs):
        shared=qt&t;wc=len(re.findall(r"[^\W_]+",p.text,re.UNICODE));lines=[s for s in p.text.splitlines() if s.strip()]
        cov=sum(weights[k] for k in t&weights.keys())/denom;coverage.append(cov)
        rows.append([len(shared)/max(1,len(qt)),cov,len(shared)/math.sqrt(max(1,wc)),
            len(shared)/max(1,len(qt|t)),sum(gw[k] for k in g&gw.keys())/gdenom,
            sum(rare[k] for k in t&rare.keys())/rare_denom,
            math.log1p(wc),math.log1p(len(qt)),float('?' in p.text),float(bool(lines) and all(s.lstrip().startswith('#') for s in lines)),
            sum(c.isdigit() for c in p.text)/max(1,len(p.text)),float(bool(qt&words(p.source_path))),
            len(t)/max(1,wc),float(p.legacy_sufficient),len(shared)/max(1,len(t))])
    return rows,coverage


def assemble(query,passages,numeric,*,profile='projected'):
    rows,coverage=lexical(query,passages)
    for i,row in enumerate(rows):
        row.extend(float(numeric[key][i]) for key in ('cosine','centered','half_centered','parent_cosine','parent_residual','rank'))
        if profile!='invariant':
            row.extend(map(float,numeric['passage_coordinates'][i]));row.extend(map(float,numeric['interactions'][i]));row.extend(map(float,numeric['differences'][i]))
        if profile in ('prior','local_prior'):
            from urdyn.system.passage_policy import features as legacy_features,relevance
            from urdyn.system.passage_weights import probability
            f=legacy_features(query,passages[i]);prior=probability(f)
            if f[5] and relevance(query,passages[i])>0:prior=max(prior,.5)
            prior=max(1e-6,min(1-1e-6,prior));row.append(math.log(prior/(1-prior)))
        if profile=='local_prior':
            row.extend(float(numeric[key][i]) for key in ('local_half','local_strong','local_full'))
        if profile=='legacy_augmented':
            from urdyn.system.passage_policy import features as legacy_features
            row.extend(legacy_features(query,passages[i]))
    return rows,coverage
