"""Produce a CPU-only audit of the frozen MaleCNS graph and selected listening pathways."""
from _bootstrap import ROOT
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pyarrow.dataset as ds

from ear_malecns.provenance import manifest, sha256, verify_manifest, write_json
from ear_malecns.snn import nt_sign

SNAPSHOT = "real_public_fixed_20261003"
JO_PATTERN = r"^JO-(A[1-4]|B[1-4])(?:_[abc])?$"
CANDIDATE_TYPES = ("AMMC-A1","AMMC013","AMMC034_a","AMMC034_b","AMMC035","WED001","WED117")


def _capture_fraction(weights_path, nodes, edges):
    """Compute retained weight / all input weight in this exact bulk table.

    This is a sensitivity diagnostic, not ground-truth fraction of cell input.
    The denominator includes all presynaptic segments listed in the release table.
    """
    ref = ds.dataset(weights_path, format="ipc")
    col = "body_post"
    cols = [col,"weight"]
    ids = nodes.bodyId.astype(int).tolist()
    denominator = Counter()
    for batch in ref.to_batches(columns=cols, filter=ds.field(col).isin(ids), batch_size=1_000_000):
        data = batch.to_pandas()
        denominator.update({int(i):int(w) for i,w in data.groupby(col).weight.sum().items()})
    num = edges.groupby("bodyId_post").weight.sum()
    table = nodes[["bodyId","type","hop","is_seed"]].copy()
    table["input_weight_frozen_graph"] = table.bodyId.map(num).fillna(0).astype(int)
    table["input_weight_bulk_segment_file"] = table.bodyId.map(denominator).fillna(0).astype(int)
    a,b=table.input_weight_frozen_graph,table.input_weight_bulk_segment_file
    if (a>b).any():
        raise ValueError("Retained input exceeds the table denominator")
    table["retained_input_fraction"] = np.divide(a, b, out=np.full(len(a), np.nan), where=b.to_numpy()!=0)
    return table


def audit(root, *, reextract=False):
    location=root/"data/processed/malecns_snapshots"/SNAPSHOT
    snapshot=verify_manifest(location)
    nodes=pd.read_parquet(location/"nodes.parquet")
    edges=pd.read_parquet(location/"edges.parquet")
    labels=pd.read_csv(location/"seed_annotation_audit.csv")
    from ear_malecns.malecns import validate_edges
    validate_edges(edges)
    ids=set(nodes.bodyId.tolist())
    seeds=set(pd.read_csv(location/"auditory_input_cells.csv").bodyId.tolist())
    endpoints=set(edges.bodyId_pre)|set(edges.bodyId_post)
    if (not endpoints.issubset(ids) or seeds != set(nodes.loc[nodes.is_seed,"bodyId"])
            or seeds != set(nodes.loc[nodes.hop==0,"bodyId"]) or seeds != set(labels[labels.selected].bodyId.tolist())):
        raise ValueError("Graph/node/seed files do not match")
    candidate=nodes[nodes.is_seed].copy()
    if (not candidate.type.str.match(JO_PATTERN).all() or not (candidate.subclass=="auditory").all()
            or not (candidate.status=="Traced").all() or edges.weight.min()<5):
        raise ValueError("Frozen graph differs from the stated input criterion")
    curve = nx.from_pandas_edgelist(edges,"bodyId_pre","bodyId_post",edge_attr="weight",create_using=nx.DiGraph)
    curve.add_nodes_from(ids)
    depth = nx.multi_source_dijkstra_path_length(curve,seeds,weight=None)
    comparison = nodes[["bodyId","type","hop"]].copy()
    comparison["shortest_directed_distance_in_original"] = comparison.bodyId.map(depth)
    if comparison.shortest_directed_distance_in_original.isna().any():
        raise ValueError("Some selected nodes are not reachable within the induced graph")
    comparison["distance_differs_from_discovery_hop"] = comparison.hop != comparison.shortest_directed_distance_in_original
    depth_crosstab = comparison.groupby(["hop","shortest_directed_distance_in_original"]).size().rename("cells")
    enriched=edges[["bodyId_pre","bodyId_post","weight"]].merge(
        nodes[["bodyId","hop","type","consensusNt"]].rename(columns={"hop":"pre_hop","type":"pre_type"}),
        left_on="bodyId_pre",right_on="bodyId",validate="many_to_one")
    enriched=enriched.merge(nodes[["bodyId","hop","type"]],left_on="bodyId_post",right_on="bodyId",
                             validate="many_to_one").rename(columns={"hop":"post_hop","type":"post_type"})
    enriched["pre_nt_prior"]=enriched.consensusNt.map(nt_sign)
    rows=enriched.groupby(["pre_hop","post_hop","pre_nt_prior"]).weight.agg(edges="count",summed_synapse_counts="sum")
    seed_rollup=candidate.groupby(["type","rootSide"],dropna=False).bodyId.count().rename("selected_cells")
    candidate_types=enriched[enriched.post_type.isin(CANDIDATE_TYPES)]
    named=candidate_types.groupby(["post_type","post_hop"]).weight.agg(total_edges="count", total_weight="sum")
    directly=candidate_types[candidate_types.pre_hop==0].groupby(["post_type","post_hop"]).weight.agg(
        direct_jo_edges="count",direct_jo_weight="sum")
    named=nodes[nodes.type.isin(CANDIDATE_TYPES)].groupby(["type","hop"]).bodyId.count().rename("cells").to_frame().join(
        named.rename_axis(index=["type","hop"])).join(directly.rename_axis(index=["type","hop"])).fillna(0)
    w_name=next(name for name in snapshot["raw_files"] if name.startswith("connectome-weights"))
    body_weights=root/"data/raw/malecns"/w_name
    data_hash=sha256(body_weights)
    if data_hash!=snapshot["raw_files"][w_name]["sha256"]:
        raise ValueError("Bulk table checksum differs from the frozen graph")
    coverage=_capture_fraction(body_weights,nodes,edges)
    coverage_summary=coverage.groupby("hop").retained_input_fraction.agg(["min","median","max"]).reset_index()
    if reextract:
        from ear_malecns.bulk import public_subgraph
        rerun_nodes,rerun_edges,rerun_seeds,_=public_subgraph(root,snapshot["query_config"])
        cols=["bodyId","hop","is_seed"]
        pd.testing.assert_frame_equal(nodes[cols].sort_values("bodyId").reset_index(drop=True),
                                      rerun_nodes[cols].sort_values("bodyId").reset_index(drop=True),check_dtype=False)
        cols=["bodyId_pre","bodyId_post","weight"]
        pd.testing.assert_frame_equal(edges[cols].sort_values(cols).reset_index(drop=True),
                                      rerun_edges[cols].sort_values(cols).reset_index(drop=True),check_dtype=False)
        if seeds!=set(rerun_seeds.bodyId):
            raise ValueError("Re-extracted JO set differs")
    out=root/"outputs/structure-audit"/datetime.now(timezone.utc).strftime("audit_%Y%m%dT%H%M%S_%fZ")
    out.mkdir(parents=True)
    rows.to_csv(out/"edge_strata.csv")
    seed_rollup.to_csv(out/"jo_by_type_and_side.csv")
    named.to_csv(out/"candidate_types.csv")
    coverage.to_csv(out/"bulk_input_coverage.csv",index=False)
    comparison.to_csv(out/"discovery_vs_shortest.csv",index=False)
    depth_crosstab.to_csv(out/"discovery_vs_shortest_counts.csv")
    write_json(out/"summary.json",dict(
        dataset=snapshot["dataset"],nodes=len(nodes),edges=len(edges),jo_inputs=len(seeds),
        hop_counts={str(h):int(n) for h,n in nodes.hop.value_counts().sort_index().items()},
        jo_subgroup_counts={k:int(v) for k,v in candidate.type.str.extract(r"JO-([AB])")[0].value_counts().items()},
        nt_prediction_counts={str(k):int(v) for k,v in nodes.consensusNt.value_counts(dropna=False).items()},
        isolated_nodes_within_frozen_graph=len(ids-endpoints),
        isolated_jo_inputs=len(seeds-endpoints),
        discovery_layer_differs_from_shortest=int(comparison.distance_differs_from_discovery_hop.sum()),
        reextracted_from_bulk=reextract,
        bulk_input_coverage=coverage_summary.to_dict("records"),
        annotation_review=snapshot["annotation_review"],
        qualifications=["Type names are MaleCNS annotations without cross-dataset identity claims.",
                        "Denominator counts available segment table inputs with all presynaptic segments.",
                        "Postsynaptic receptor effects, synaptic strengths and physiological responses are unknown."]))
    write_json(out/"manifest.json",manifest(list(out.iterdir()),source="AUDIT_MALECNS_V1_0_FROZEN_GRAPH",
        snapshot_manifest_sha256=sha256(location/"manifest.json"), raw_segment_table_sha256=data_hash,
        script_sha256=sha256(Path(__file__))))
    return out


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reextract",action="store_true",help="Also rebuild selection from the official local tables")
    print(audit(ROOT,reextract=parser.parse_args().reextract),flush=True)
