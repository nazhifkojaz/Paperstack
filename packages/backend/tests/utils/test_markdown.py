import pytest

from app.utils.markdown import without_emphasis


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("**Abstract** We scale to 28 _._ 4", "Abstract We scale to 28 . 4"),
        ("where _dk_ is large, see _arXiv_.", "where dk is large, see arXiv."),
        ("the train_set_a and 2 ** 3", "the train_set_a and 2 ** 3"),
    ],
)
def test_emphasis_is_taken_out_and_nothing_else(text: str, words: str):
    assert without_emphasis(text) == words
