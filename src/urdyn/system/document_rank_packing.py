"""Competing whole-budget selectors, never operational-memory replacement."""
import math
from urdyn.system.passage_policy import Selection,context,component,encode


def pack(passages,brain,budget,scores,coverage,*,method='greedy',threshold=.5,pairwise=None):
    base=context(brain,());cost0=len(encode(base));costs=[len(encode(component(p)))+1 for p in passages]
    eligible=[i for i,p in enumerate(scores) if p>=threshold];values=[max(0,p-threshold+.01) for p in scores]
    if method=='graph' and pairwise is not None:
        # Query-weighted links, not adjacency. Keep an absolute direct gate.
        values=[values[i]+.15*max((max(0,float(pairwise[i][j])-.65)*values[j] for j in eligible if i!=j),default=0)
            if scores[i]>=threshold else 0 for i in range(len(passages))]
    capacity=budget-cost0+1
    def greedy(ratio):
        chosen=[];used=0;covered=0
        while True:
            options=[]
            for i in eligible:
                if i in chosen or used+costs[i]>capacity:continue
                gain=values[i]
                if method=='coverage':gain+=.15*max(0,coverage[i]-covered)
                if method=='mmr' and chosen and pairwise is not None:
                    # Penalty only, never deduplicate or rewrite canonical text.
                    gain-=.1*max(max(0,float(pairwise[i][j])-.8) for j in chosen)
                if gain<=0:continue
                options.append(((gain/costs[i] if ratio else gain),gain,-i,i))
            if not options:break
            i=max(options)[-1];chosen.append(i);used+=costs[i];covered=max(covered,coverage[i])
        return chosen
    def objective(chosen):
        return sum(values[i] for i in chosen)+(.15*max((coverage[i] for i in chosen),default=0) if method=='coverage' else 0)
    choices=[greedy(True),greedy(False)]
    if method=='knapsack' and capacity>0:
        # Conservative quantization, exact integer-cost final validation below.
        quantum=16;limit=capacity//quantum
        states={0:(0.,())}
        for i in eligible:
            cost=math.ceil(costs[i]/quantum);previous=list(states.items())
            for old,(value,chosen) in previous:
                new=old+cost
                if new<=limit and value+values[i]>states.get(new,(-1,()))[0]:states[new]=(value+values[i],(*chosen,i))
        choices.append(list(max(states.values(),key=lambda x:x[0])[1]))
    chosen=max(choices,key=objective);selected=tuple(passages[i] for i in chosen)
    payload=context(brain,selected) if cost0<=budget else None;used=len(encode(payload)) if payload is not None else 0
    assert used<=budget
    selected_refs={p.reference for p in selected};allowed={passages[i].reference for i in eligible}
    reasons=tuple((p.reference,'selected' if p.reference in selected_refs else 'not_selected_budget' if p.reference in allowed else 'policy_pruned') for p in passages)
    return Selection(selected,tuple(passages[i] for i in eligible),reasons,objective(chosen),payload,used)
