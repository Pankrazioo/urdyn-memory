"""Tests for `Urdyn.recall()`."""

import pytest

from urdyn import Urdyn


def test_recall_finds_exact_match(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("SQLite was selected for the first storage implementation.")

    results = cx.recall("SQLite")

    assert len(results) == 1
    assert "SQLite" in results[0].content


def test_recall_finds_partial_match(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("The public API must not expose raw SQL.")

    results = cx.recall("public API")

    assert len(results) == 1


def test_recall_is_case_insensitive(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("SQLite was selected for the first storage implementation.")

    results = cx.recall("sqlite")

    assert len(results) == 1


def test_recall_with_no_matches_returns_empty_list(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("unrelated content")

    results = cx.recall("nonexistent-term-xyz")

    assert results == []


def test_recall_on_empty_workspace_returns_empty_list(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")

    results = cx.recall("anything")

    assert results == []


def test_recall_rejects_empty_query(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")

    with pytest.raises(ValueError):
        cx.recall("")


def test_recall_rejects_whitespace_only_query(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")

    with pytest.raises(ValueError):
        cx.recall("   ")


def test_recall_respects_limit(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    for i in range(5):
        cx.remember(f"repeated memory number {i}")

    results = cx.recall("repeated", limit=2)

    assert len(results) == 2


def test_recall_rejects_non_positive_limit(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("something")

    with pytest.raises(ValueError):
        cx.recall("something", limit=0)


def test_recall_ranks_more_occurrences_higher(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("apple")
    cx.remember("apple apple apple")
    cx.remember("apple apple")

    results = cx.recall("apple")

    assert [m.content for m in results] == [
        "apple apple apple",
        "apple apple",
        "apple",
    ]


def test_recall_tie_breaks_by_most_recent_first(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    first = cx.remember("banana one")
    second = cx.remember("banana two")

    results = cx.recall("banana")

    assert [m.memory_id for m in results] == [second.memory_id, first.memory_id]


def test_recall_ordering_is_deterministic_across_calls(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("orange fruit")
    cx.remember("orange orange fruit")
    cx.remember("plain orange")

    first_call = cx.recall("orange")
    second_call = cx.recall("orange")

    assert [m.memory_id for m in first_call] == [m.memory_id for m in second_call]


def test_recall_returns_multiple_relevant_results(tmp_path):
    cx = Urdyn.init(tmp_path, "dev")
    cx.remember("SQLite was selected for the first storage implementation.")
    cx.remember("The public API must not expose raw SQL.")

    sqlite_results = cx.recall("SQLite")
    api_results = cx.recall("public API")

    assert len(sqlite_results) == 1
    assert len(api_results) == 1


def test_get_memories_matches_get_memory_in_one_read(tmp_path):
    from urdyn import Urdyn
    cx = Urdyn.create(tmp_path / "b", "general")
    old = cx.remember("Il pane arriva alle sette.", kind="note")
    new = cx.remember("Il pane arriva alle sei.", kind="note", supersedes=old.memory_id)
    absent = next(c * 32 for c in "0123" if c * 32 not in (old.memory_id, new.memory_id))
    ids = [new.memory_id, old.memory_id, absent]
    assert cx.get_memories(ids) == {mid: cx.get_memory(mid) for mid in ids}
    assert cx.get_memories(ids)[old.memory_id] is None  # superseded: history is explicit
    assert cx.get_memories(ids, allow_history=True)[old.memory_id] == cx.get_memory(old.memory_id, allow_history=True)
    assert cx.get_memories([]) == {}
    with pytest.raises(ValueError):
        cx.get_memories(["not an id"])
    with pytest.raises(ValueError):
        cx.get_memories(new.memory_id)  # a string is not a list of ids
    with pytest.raises(ValueError):
        cx.get_memories([new.memory_id] * (cx.MAX_MEMORIES_PER_READ + 1))


def test_get_memories_keeps_evidence_order_and_refuses_a_corrupted_role(tmp_path):
    import sqlite3
    from urdyn import Urdyn, UrdynStorageError
    cx = Urdyn.create(tmp_path / "b", "general")
    proof, note = cx.add_evidence("Fattura del 3 marzo.", kind="user_confirmation"), cx.add_evidence("Detto dal fornitore.")
    lesson = cx.remember("Il pesce arriva il martedì.", kind="lesson", epistemic_state="verified",
                         evidence=[note], supporting_evidence=[proof])
    plain = cx.remember("Il pane arriva alle sei.")
    batch = cx.get_memories([lesson.memory_id, plain.memory_id])
    assert batch == {lesson.memory_id: cx.get_memory(lesson.memory_id), plain.memory_id: cx.get_memory(plain.memory_id)}
    assert batch[lesson.memory_id].evidence_ids == cx.get_memory(lesson.memory_id).evidence_ids
    assert batch[lesson.memory_id].supporting_evidence_ids == (proof.evidence_id,)
    connection = sqlite3.connect(cx.path / ".urdyn" / "memory.db")
    with connection:
        connection.execute("UPDATE memory_evidence SET role = 'weird' WHERE memory_id = ?", (lesson.memory_id,))
    connection.close()
    with pytest.raises(UrdynStorageError):
        cx.get_memory(lesson.memory_id)
    with pytest.raises(UrdynStorageError):
        cx.get_memories([plain.memory_id, lesson.memory_id])
