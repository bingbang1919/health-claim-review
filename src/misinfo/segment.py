"""Split posts into sentences, keeping each sentence's exact position.

Every segment records start_char and end_char, and the rule is strict:

    post_text[start_char:end_char] == segment_text

So any sentence quoted in a report can be checked against the original
post character for character. Nothing is reworded, cleaned, or fixed up
inside a segment; trimming only moves the start and end.

Positions count Unicode code points, as both Python and PostgreSQL do
(an emoji is one character). JavaScript counts UTF-16 units instead, so
an emoji counts as two there: something to remember if a web page ever
highlights these quotes.

The rules are simple and deterministic on purpose (no NLP library):
  * a blank line ends a sentence; a single line break does not, because
    posts break lines mid-sentence and in lists ("589 Deaths" alone,
    cut from the VAERS list it belongs to, would lose its meaning)
  * . ! ? or … followed by a space ends a sentence, unless the period
    belongs to an abbreviation like "Dr." or "U.S."
  * leading @mentions (reply addressing) and trailing links are trimmed
  * pieces without at least two real words (only links, mentions,
    hashtags, emoji) are dropped: there is nothing there to classify
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Recorded with every stored segment. Change it whenever the rules change,
# so segments made under different rules can be told apart.
SEGMENTER = "sentences-v1"

MIN_WORDS = 2

# A sentence ends at a blank line, or at end punctuation (plus any closing
# quotes or brackets) that is followed by whitespace or the end of the text.
BOUNDARY = re.compile(r"\n[ \t]*\n\s*|[.!?…]+[\"'”’)\]]*(?=\s|$)")

ABBREVIATIONS = {
    "dr", "mr", "mrs", "ms", "prof", "st", "vs", "etc", "e.g", "i.e", "no",
    "fig", "jr", "sr", "inc", "dept", "approx", "est", "vol",
}
LEADING_MENTIONS = re.compile(r"^(?:@\w+[\s,:]*)+")
TRAILING_LINKS = re.compile(r"(?:\s*https?://\S+)+$")

# For the "has real words" check only; never applied to stored text.
NOT_WORDS = re.compile(r"https?://\S+|[@#]\w+|&\w+;")
WORD = re.compile(r"[^\W\d_]{2,}")      # 2+ letters, any alphabet


@dataclass(frozen=True)
class Segment:
    position: int       # 0, 1, 2... within the post (kept segments only)
    start_char: int     # inclusive
    end_char: int       # exclusive
    text: str


def split_sentences(text: str | None) -> list[Segment]:
    if not text:
        return []

    spans = []
    start = 0
    for match in BOUNDARY.finditer(text):
        if match.group().startswith("\n"):
            spans.append((start, match.start()))
        elif _is_abbreviation(text, match):
            continue
        else:
            spans.append((start, match.end()))
        start = match.end()
    spans.append((start, len(text)))

    segments = []
    for span_start, span_end in spans:
        trimmed = _trim(text, span_start, span_end)
        if trimmed is None:
            continue
        s, e = trimmed
        if len(WORD.findall(NOT_WORDS.sub(" ", text[s:e]))) < MIN_WORDS:
            continue
        segments.append(Segment(len(segments), s, e, text[s:e]))
    return segments


def _is_abbreviation(text: str, match: re.Match) -> bool:
    """Is this period part of an abbreviation rather than a sentence end?"""
    if match.group().rstrip("\"'”’)]") != ".":
        return False                        # "!", "?", "..." always end a sentence
    before = re.search(r"(\S+)$", text[:match.start()])
    if not before:
        return False
    word = before.group(1).lstrip("(\"'“‘").lower()
    return (word in ABBREVIATIONS
            or re.fullmatch(r"[a-z]", word) is not None            # initials: "J. Smith"
            or re.fullmatch(r"(?:[a-z]\.)+[a-z]", word) is not None)  # "U.S." "e.g."


def _trim(text: str, start: int, end: int) -> tuple[int, int] | None:
    """Move start/end inward past whitespace, leading @mentions, and
    trailing links. Returns None if nothing is left."""
    piece = text[start:end]
    lead = len(piece) - len(piece.lstrip())
    start += lead
    piece = piece.lstrip()

    mentions = LEADING_MENTIONS.match(piece)
    if mentions:
        start += mentions.end()
        piece = piece[mentions.end():]

    links = TRAILING_LINKS.search(piece)
    if links:
        piece = piece[:links.start()]
    piece = piece.rstrip()
    end = start + len(piece)
    return (start, end) if end > start else None


def segment_run(conn, run_id: int) -> None:
    """Split every not-yet-segmented authored post collected in a run.

    Free (no API calls) and safe to repeat: a post that already has
    segments is skipped, so earlier segments (and any classifications
    that point at them) are never changed.
    """
    from misinfo import db   # imported here so the splitter itself stays database-free

    if db.get_run(conn, run_id) is None:
        print(f"Run {run_id} does not exist.")
        return
    posts = db.posts_to_segment(conn, run_id)
    stored = empty = 0
    for post in posts:
        segments = split_sentences(post["text"])
        if segments:
            db.insert_segments(conn, post["id"], segments, SEGMENTER)
            stored += len(segments)
        else:
            empty += 1
    print(f"Segmenting authored posts collected in run {run_id} ({SEGMENTER}):")
    print(f"  {len(posts)} posts to split (posts already split are skipped): "
          f"{len(posts) - empty} gave {stored} sentences, {empty} had no usable sentence")
