"""Request-local Unicode BM25 and dense/sparse rank consensus; no stopword gates."""
import math,re
from collections import Counter


def scores(query,passages,k1=1.2,b=.75):
    ts=[Counter(re.findall(r"[^\W_]+",p.text.casefold(),re.UNICODE)) for p in passages]
    qt=set(re.findall(r"[^\W_]+",query.casefold(),re.UNICODE));n=len(ts)
    lengths=[sum(t.values()) for t in ts];mean=sum(lengths)/max(1,n)
    df=Counter(w for t in ts for w in t)
    result=[]
    for t,length in zip(ts,lengths):
        value=0.
        for word in qt:
            tf=t[word]
            if not tf:continue
            idf=math.log1p((n-df[word]+.5)/(df[word]+.5))
            value+=idf*tf*(k1+1)/(tf+k1*(1-b+b*length/max(1,mean)))
        result.append(value)
    return result

