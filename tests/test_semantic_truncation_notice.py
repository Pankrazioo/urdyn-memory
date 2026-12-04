"""Legacy single-window loss must be observable without disclosing private text."""
import types
import pytest


def test_legacy_overflow_warns_and_preserves_encoder_output():
    np=pytest.importorskip('numpy')
    from urdyn._semantic import _OnnxTextEncoder,SemanticTruncationWarning
    encoding=types.SimpleNamespace(ids=[1,2],attention_mask=[1,1],overflowing=[object()])
    tokenizer=types.SimpleNamespace(encode_batch=lambda texts:[encoding])
    model=object.__new__(_OnnxTextEncoder);model._tokenizer=tokenizer;model._input_names={'input_ids','attention_mask'}
    model._session=types.SimpleNamespace(run=lambda *args:[np.ones((1,2,4),dtype=np.float32)])
    secret='Sensitive synthetic text must not appear in warnings'
    with pytest.warns(SemanticTruncationWarning) as captured:result=model._encode_batch([secret])
    assert secret not in str(captured[0].message)
    assert np.array_equal(result,np.ones((1,4),dtype=np.float32))
    encoding.overflowing=[]
    import warnings
    with warnings.catch_warnings(record=True) as quiet:
        warnings.simplefilter('always');model._encode_batch(['short'])
    assert not quiet
