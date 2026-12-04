"""Public-API-only client for an installed Urdyn wheel.

Run from outside the checkout: python general_query_client.py --root NEW_DIRECTORY
Add --semantic only when the pinned ONNX assets are already cached locally.
"""
import argparse
import json
from pathlib import Path

from urdyn import BrainBinding, BrainRouter, BrainRoutingError, Urdyn


def run(root: Path, semantic: bool) -> dict:
    root.mkdir(parents=True, exist_ok=False)
    alpha = Urdyn.create(root / "alpha")
    beta = Urdyn.create(root / "beta")
    old = alpha.remember("Argo discontinued bronze interpreter", kind="environment")
    current = alpha.remember("Argo runtime requires Python313", kind="environment",
                             supersedes=old.memory_id)
    other = beta.remember("Argo runtime requires Python312", kind="environment")
    router = BrainRouter({"alpha": BrainBinding(alpha.urdyn_id, alpha.path),
                          "beta": BrainBinding(beta.urdyn_id, beta.path)})
    selected = router.resolve("alpha")
    direct = selected.query("Argo runtime", kinds=["environment"])
    hit = next(h for h in direct.hits if h.memory.memory_id == current.memory_id)
    assert hit.decision == "admitted" and hit.provenance == ()
    assert all(h.reference.brain_id == alpha.urdyn_id and
               h.memory.memory_id != other.memory_id for h in direct.hits)
    current_search = selected.query("discontinued bronze", kinds=["environment"])
    historical = selected.query("discontinued bronze", kinds=["environment"], include_history=True)
    assert not any(h.memory.memory_id == old.memory_id for h in current_search.hits)
    old_hit = next(h for h in historical.hits if h.memory.memory_id == old.memory_id)
    assert old_hit.decision == "candidate" and not old_hit.is_current
    assert old_hit.superseded_by[0].memory_id == current.memory_id
    negative_incomplete = selected.query("tropical penguins orbit Neptune")
    assert not negative_incomplete.search_complete and not negative_incomplete.abstained
    try:
        router.resolve("Argo")
    except BrainRoutingError as error:
        refused = str(error)
    else:
        raise AssertionError("Unregistered Brain was accepted")
    report = {"direct": direct.to_dict(), "historical": historical.to_dict(),
              "current_search": current_search.to_dict(),
              "negative_incomplete": negative_incomplete.to_dict(), "unauthorized": refused}
    if semantic:
        selected.semantic_setup()
        assert selected.semantic_state().status == "ready"
        selected = router.resolve("alpha", handle=selected)
        negative = selected.query("tropical penguins orbit Neptune")
        assert negative.search_complete and negative.abstained
        paraphrase = selected.query("Which interpreter must execute Argo?", kinds=["environment"])
        proposal = next(h for h in paraphrase.hits if h.memory.memory_id == current.memory_id)
        assert proposal.decision == "candidate" and proposal.semantic_score is not None
        assert paraphrase.admitted_count == 0
        report.update(negative_complete=negative.to_dict(), paraphrase=paraphrase.to_dict())
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--semantic", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.semantic), indent=2))
