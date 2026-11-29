"""Chatbox paging tests."""

from vrchat_agent.chat import pages


def test_pages_respect_limits():
    text = "word " * 100
    split = pages(text)
    assert all(len(p) <= 144 for p in split)
    assert " ".join(split).split() == text.split()
    assert all(p.count("\n") <= 8 for p in pages("\n".join("x" * 20)))
    assert [len(p) for p in pages("y" * 300)] == [144, 144, 12]
