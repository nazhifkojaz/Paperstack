from time import perf_counter

import pytest

from app.utils.markdown import without_emphasis


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("**Abstract** We scale to 28 _._ 4", "Abstract We scale to 28 . 4"),
        ("where _dk_ is large, see _arXiv_.", "where dk is large, see arXiv."),
        ("the train_set_a and 2 ** 3", "the train_set_a and 2 ** 3"),
        ("**Table\n2.** uses _d_model_ twice", "Table\n2. uses d_model twice"),
    ],
)
def test_emphasis_is_taken_out_and_nothing_else(text: str, words: str):
    assert without_emphasis(text) == words


@pytest.mark.parametrize("piece", ["**a ", "_a ", "_a", "a_", "**", "_", "** ", "*a"])
def test_no_text_can_keep_the_server_busy(piece: str):
    text = (piece * 20_000)[:20_000]
    started = perf_counter()
    without_emphasis(text)
    # The old patterns needed half a second for this, and four times as long for
    # every text twice as long.
    assert perf_counter() - started < 0.1
