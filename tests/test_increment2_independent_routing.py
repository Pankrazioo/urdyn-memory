"""Independent routing checks: explicit keys, path and identity, no fallback."""
import pytest
from urdyn import Urdyn


def routing_api():
    from urdyn import BrainBinding, BrainRouter, BrainRoutingError
    return BrainBinding, BrainRouter, BrainRoutingError


def test_explicit_routing_isolated_even_for_identical_content(tmp_path):
    Binding, Router, Error = routing_api()
    a = Urdyn.create(tmp_path / 'one', 'general')
    b = Urdyn.create(tmp_path / 'two', 'general')
    ma = a.remember('harbor violet handbook', kind='note')
    mb = b.remember('harbor violet handbook', kind='note')
    mapping = {'alpha': Binding(a.urdyn_id, a.path), 'beta': Binding(b.urdyn_id, b.path)}
    router = Router(mapping)
    mapping.clear()
    for key, target, expected, other in [('alpha', a, ma, mb), ('beta', b, mb, ma)]:
        result = router.resolve(key).query('harbor violet handbook', kinds=['note'])
        assert result.brain_id == target.urdyn_id
        assert {h.memory.memory_id for h in result.hits if h.decision == 'admitted'} == {expected.memory_id}
        assert all(h.reference.brain_id == target.urdyn_id and h.memory.memory_id != other.memory_id for h in result.hits)
    with pytest.raises(Error):
        router.resolve('Alpha')
    with pytest.raises(Error):
        router.resolve('harbor violet handbook')


def test_mismatched_handle_and_incorrect_binding_are_refused(tmp_path):
    Binding, Router, Error = routing_api()
    a = Urdyn.create(tmp_path / 'a', 'general')
    b = Urdyn.create(tmp_path / 'b', 'general')
    router = Router({'a': Binding(a.urdyn_id, a.path), 'bad': Binding(a.urdyn_id, b.path),
                     'missing': Binding(a.urdyn_id, tmp_path / 'missing')})
    assert router.resolve('a', handle=a).urdyn_id == a.urdyn_id
    for key, handle in [('a', b), ('bad', None), ('missing', None)]:
        with pytest.raises(Error):
            router.resolve(key, handle=handle)


def test_replaced_brain_at_same_path_is_not_accepted(tmp_path):
    Binding, Router, Error = routing_api()
    path = tmp_path / 'brain'
    a = Urdyn.create(path, 'general')
    router = Router({'a': Binding(a.urdyn_id, path)})
    original = router.resolve('a')
    path.rename(tmp_path / 'original')
    replacement = Urdyn.create(path, 'general')
    assert replacement.urdyn_id != a.urdyn_id
    with pytest.raises(Error):
        router.resolve('a')
    with pytest.raises(Error):
        router.resolve('a', handle=original)
    from urdyn import UrdynError
    with pytest.raises(UrdynError):
        original.query('any topic')
