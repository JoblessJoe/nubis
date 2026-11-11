from src import embed


def test_unload_if_idle_only_after_timeout():
    embed._model = object()
    embed._last_used = 1000.0
    assert not embed.unload_if_idle(now=1000.0 + embed.IDLE_UNLOAD_S - 1)
    assert embed._model is not None
    assert embed.unload_if_idle(now=1000.0 + embed.IDLE_UNLOAD_S)
    assert embed._model is None and embed._reranker is None
    assert not embed.unload_if_idle(now=99999.0)  # nothing loaded
