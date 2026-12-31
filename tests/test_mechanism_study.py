from collections import Counter
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from ear_malecns.controls import stratified_rewire
from ear_malecns.events import as_bins, count_by_channel, event_digest, match_counts, uniform_times
from ear_malecns.mechanism_study import trial_contrasts, validate_plan
from ear_malecns.view_templates import study_html


def test_event_matching_uses_common_channel_minima_on_exact_grid():
    shape=(2,11,.001)
    window=(2,8)
    a=(np.array([0,0,0,1,1,1]),np.array([1,2,3,4,7,9])*.001)
    b=(np.array([0,0,0,0,1,1]),np.array([0,2,4,5,4,10])*.001)
    sets,target=match_counts({36:a,72:b},36,shape,window,seed=42)
    assert target.tolist()==[2,1]
    for key in sets:
        result=sets[key]
        assert count_by_channel(result,shape,window).tolist()==[2,1]
        c,t=result
        assert {(i,round(s*1000)) for i,s in zip(c,t) if s<.002 or s>=.008}=={(0,1),(1,9)}
        assert count_by_channel(uniform_times(result,shape,window,5),shape,window).tolist()==[2,1]
    again,_=match_counts({72:b,36:a},36,shape,window,seed=42)
    assert event_digest(*again[72])==event_digest(*sets[72])


@pytest.mark.parametrize("channels, times", [([0,0],[.1,.1]),([0],[.105]),([1],[.1]),([0],[1.0])])
def test_invalid_event_bins_rejected(channels,times):
    with pytest.raises(ValueError):
        as_bins((np.asarray(channels),np.asarray(times)),1,100,.01)


def test_rewiring_keeps_presynaptic_weights_and_target_strata():
    nodes=pd.DataFrame(dict(bodyId=list(range(1,9)),hop=[0,0,0,0,1,1,1,2],
                            consensusNt=["gaba","gaba","ach","ach",None,None,None,None]))
    edges=pd.DataFrame([(1,5,10),(2,6,8),(3,5,5),(4,7,12),(4,8,9),(5,5,7)],
                       columns=["bodyId_pre","bodyId_post","weight"])
    draws=[stratified_rewire(edges,nodes,seed,attempts_per_edge=3) for seed in range(10)]
    assert any(result.bodyId_post.tolist()!=edges.bodyId_post.tolist() for result,_ in draws)
    output,stats=next((result,stats) for result,stats in draws if stats["changed_edges"]>0)
    assert output.bodyId_pre.tolist()==edges.bodyId_pre.tolist()
    assert output.weight.tolist()==edges.weight.tolist()
    assert Counter(output.bodyId_post)==Counter(edges.bodyId_post)
    assert (output.iloc[-1]==edges.iloc[-1]).all()
    assert stats["changed_edges"]>0 and 0<stats["original_endpoint_overlap"]<1
    grouped=lambda df: Counter((b,a<=2) for a,b in zip(df.bodyId_pre,df.bodyId_post))
    assert grouped(output)==grouped(edges)
    pd.testing.assert_frame_equal(draws[0][0],stratified_rewire(edges,nodes,0,attempts_per_edge=3)[0])


def test_study_contrasts_pair_seed_effects_and_have_one_primary():
    plan=json.loads((Path(__file__).parents[1]/"configs/mechanism_study.json").read_text())
    plan.update(trial_seeds=[11,23],sensitivity_w0_mv=[])
    validate_plan(plan)
    rows=[]
    for seed in plan["trial_seeds"]:
        for ipi in plan["ipi_ms"]:
            for source,timing,topo,mean in [
                ("mechanical","raw","original",50),("flat","raw","original",30),
                ("mechanical","matched","original",25),("mechanical","uniform","original",15),
                ("mechanical","matched","stratified",23),("mechanical","uniform","stratified",20),
            ]:
                rows.append(dict(seed=seed,ipi_ms=ipi,source=source,timing=timing,topology=topo,w0_mv=1.,
                                 downstream_stimulus_spikes=mean+seed,input_stimulus_events=100,
                                 hop1_active_fraction=.5,hop2_active_fraction=0.))
    summary,_=trial_contrasts(rows,plan)
    primary=[stat for stat in summary if stat["primary"]]
    assert len(primary)==1 and primary[0]["mean"]==primary[0]["ci95_low"]==primary[0]["ci95_high"]==7


def test_report_json_is_inert_and_has_offline_mode():
    embedded=study_html({"model":"</script><script>alert(1)</script>"})
    assert "\\u003c/script>" in embedded and "<script>alert(1)</script>" not in embedded
    assert 'data-online="false"' in embedded
    assert "/*STUDY_SCRIPT*/" not in embedded
