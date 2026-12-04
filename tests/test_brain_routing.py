"""Routing preserves identity across reopen and same-Brain restore."""
import pytest

from urdyn import BrainBinding, BrainRouter, BrainRoutingError, Urdyn
from urdyn.backup import create_backup, restore_backup


def test_restore_and_reopen_preserve_registered_identity(tmp_path):
    cx = Urdyn.create(tmp_path / "brain")
    memory = cx.remember("Argo runtime requires Python313", kind="environment")
    router = BrainRouter({"selected": BrainBinding(cx.urdyn_id, cx.path)})
    archive = tmp_path / "brain.zip"
    create_backup(cx.path, archive)
    cx.remember("Argo temporary discarded fact")
    restore_backup(cx.path, archive)
    opened = router.resolve("selected")
    assert opened.urdyn_id == cx.urdyn_id
    assert router.resolve("selected", handle=cx) is cx
    assert {h.memory.memory_id for h in opened.query("Argo runtime").hits
            if h.decision == "admitted"} == {memory.memory_id}


def test_incompatible_profile_and_copied_brain_handle_refused(tmp_path):
    import shutil
    cx = Urdyn.create(tmp_path / "brain")
    router = BrainRouter({"selected": BrainBinding(cx.urdyn_id, cx.path)})
    shutil.copytree(cx.path, tmp_path / "copy")
    copied = Urdyn.open(tmp_path / "copy")
    with pytest.raises(BrainRoutingError):
        router.resolve("selected", handle=copied)
    incompatible = Urdyn(cx.path, "coding", cx.urdyn_id)
    with pytest.raises(BrainRoutingError):
        router.resolve("selected", handle=incompatible)
    with pytest.raises(BrainRoutingError):
        router.resolve("selected", handle=object())


@pytest.mark.parametrize("bindings", [None, [], {"": None}, {"a": object()}])
def test_invalid_bindings(bindings):
    with pytest.raises(ValueError):
        BrainRouter(bindings)


def test_unknown_and_invalid_identifier_never_fall_back(tmp_path):
    cx = Urdyn.create(tmp_path / "brain")
    router = BrainRouter({"exact": BrainBinding(cx.urdyn_id, cx.path)})
    for key in ("EXACT", " exact", "other", None, []):
        with pytest.raises(BrainRoutingError):
            router.resolve(key)
