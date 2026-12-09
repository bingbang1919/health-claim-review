"""Tests for sentence splitting. The key property: every segment is an
exact slice of the original text, so quotes can always be verified."""
import json

import pytest

from misinfo.config import PROJECT_ROOT
from misinfo.segment import split_sentences


def texts(text):
    return [s.text for s in split_sentences(text)]


def assert_exact(text):
    for seg in split_sentences(text):
        assert text[seg.start_char:seg.end_char] == seg.text


def test_basic_sentences_and_positions():
    segs = split_sentences("Vaccines cause autism. Do your own research! Why trust them?")
    assert [s.text for s in segs] == ["Vaccines cause autism.", "Do your own research!",
                                      "Why trust them?"]
    assert [s.position for s in segs] == [0, 1, 2]


def test_abbreviations_and_initials_do_not_split():
    assert texts("Dr. Smith said the U.S. bans it. J. Doe disagrees strongly.") == [
        "Dr. Smith said the U.S. bans it.", "J. Doe disagrees strongly."]


def test_decimals_and_links_do_not_split():
    assert texts("Take 2.5 grams daily. See https://example.org/a.b for more info.") == [
        "Take 2.5 grams daily.", "See https://example.org/a.b for more info."]


def test_blank_line_splits_but_single_line_break_does_not():
    text = "VAERS shows\n589 Deaths\n1,732 Life Threatening\n\nDo your research"
    assert texts(text) == ["VAERS shows\n589 Deaths\n1,732 Life Threatening", "Do your research"]


def test_reply_mentions_and_trailing_links_are_trimmed():
    text = "@alice @bob_2 Fluoride lowers IQ in kids. https://t.co/abc https://t.co/def"
    segs = split_sentences(text)
    assert [s.text for s in segs] == ["Fluoride lowers IQ in kids."]
    assert segs[0].start_char == text.index("Fluoride")


def test_pieces_without_real_words_are_dropped():
    assert texts("Truth.\n\n#vaccines https://t.co/n6iMFDBtF4") == []
    assert texts("@cnnbrk @USATODAY https://t.co/x") == []
    assert texts("🔥🔥🔥 #detox #cleanse") == []


def test_hashtags_inside_a_sentence_are_kept():
    assert texts("#Vaccines are #poison for kids.") == ["#Vaccines are #poison for kids."]


def test_closing_quotes_stay_with_their_sentence():
    assert texts('He said "vaccines are garbage." Then he left the room.') == [
        'He said "vaccines are garbage."', "Then he left the room."]


def test_emoji_offsets_count_code_points():
    text = "😡😡 Ivermectin cures cancer. Big Pharma hides it."
    segs = split_sentences(text)
    assert segs[1].start_char == text.index("Big")
    assert_exact(text)


@pytest.mark.parametrize("text", [None, "", "   ", "\n\n\n"])
def test_empty_input(text):
    assert split_sentences(text) == []


def test_every_demo_post_splits_into_exact_slices():
    data = json.loads((PROJECT_ROOT / "fixtures" / "demo_posts.json").read_text())
    for post in data["posts"]:
        if post.get("text"):
            assert_exact(post["text"])
