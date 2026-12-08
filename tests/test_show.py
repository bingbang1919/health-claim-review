"""Tests for the `misinfo show` text helpers (no database needed)."""
from misinfo.show import clean_text, describe_type, wrap


def test_terminal_escape_codes_are_removed():
    # "\x1b[2J" clears the screen; "\x1b[31m" turns text red.
    hostile = "normal \x1b[2J\x1b[31mred text\x1b[0m end"
    cleaned = clean_text(hostile)
    assert "\x1b" not in cleaned
    assert cleaned == "normal [2J[31mred text[0m end"


def test_newlines_and_extra_spaces_are_collapsed():
    assert clean_text("line one\n\nline two\t  done") == "line one line two done"


def test_missing_and_empty_text_are_labeled():
    assert clean_text(None) == "[no text available]"
    assert clean_text("\n \t") == "[empty text]"


def test_wrap_indents_every_line():
    lines = wrap("word " * 60, indent=4).splitlines()
    assert len(lines) > 1
    assert all(line.startswith("    ") for line in lines)


def test_describe_type():
    assert describe_type({"post_type": "original", "referenced_platform_post_id": None}) == "original"
    assert describe_type({"post_type": "repost", "referenced_platform_post_id": "42"}) == "repost of 42"
    assert describe_type({"post_type": "reply", "referenced_platform_post_id": None}) == "reply to"
