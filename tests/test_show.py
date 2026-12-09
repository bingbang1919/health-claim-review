"""Tests for the `misinfo show` text helpers (no database needed)."""
from misinfo.show import clean_text, describe_type, shared_from, wrap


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


def post(post_type, ref=None, authorship="authored", text="hello"):
    return {"post_type": post_type, "referenced_platform_post_id": ref,
            "authorship": authorship, "text": text}


def test_describe_type_authored_posts():
    assert describe_type(post("original")) == "original"
    assert describe_type(post("reply")) == "reply to"
    assert describe_type(post("quote", "7")) == "quote of 7"


def test_reposts_are_labeled_shared_with_original_author():
    label = describe_type(post("repost", "42", "shared", "RT @someone_else: cures cancer"))
    assert label == "repost of 42  ·  SHARED, not authored (@someone_else's words)"


def test_repost_without_rt_prefix_still_labeled_shared():
    label = describe_type(post("repost", None, "shared", None))
    assert label == "repost of  ·  SHARED, not authored (someone else's words)"


def test_unknown_authorship_is_flagged():
    assert describe_type(post("unknown", None, "unknown")) == "unknown  ·  authorship unknown"


def test_shared_from():
    assert shared_from("RT @Val_123: text") == "Val_123"
    assert shared_from("I agree with RT @x: no") is None    # only at the start
    assert shared_from(None) is None
