"""Without a card, the API refuses with a message that says how to lift the limit; the qr command line prints it,
and a long Retry-After (today's run time, until midnight UTC) reads as hours and minutes."""

from quietrobot_sandboxes.cli import _wait_words


def test_wait_words():
    assert _wait_words(45) == "45 s"
    assert _wait_words(119) == "119 s"
    assert _wait_words(12 * 60) == "12 min"
    assert _wait_words(3 * 3600 + 5 * 60) == "3 h 5 min"
    assert _wait_words(3600) == "1 h 0 min"
