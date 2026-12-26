"""Text helpers: markdown normalization, block splitting and grounding checks.

Everything here is pure and stdlib-only, so the rule "every recipe line is backed
by a sentence of the page" can be unit tested without a browser or a model.

The page markdown is the single source of truth: the model only ever sees blocks
carrying ``[b<id>]`` markers, and the quotes it returns are checked against the
same text after both sides went through :func:`normalize`.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from html import unescape

MIN_CONTENT_CHARS = 500
PREVIEW_CHARS_PER_BLOCK = 240
PREVIEW_TOTAL_CHARS = 120_000
EXTRACTIVE_THRESHOLD = 0.8

# Typographic characters that would break a verbatim comparison: quotes, dashes,
# ellipsis and the non-breaking spaces that web editors insert.
TYPOGRAPHIC = str.maketrans(
    {
        "\u00a0": " ",
        "\u2007": " ",
        "\u2009": " ",
        "\u202f": " ",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2033": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2026": "...",
    }
)

# Markdown emphasis, strikethrough, inline code and backslash escapes carry no
# meaning for the comparison.
_MARKUP_CHARS = str.maketrans("", "", "*_~`\\")

_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_BLOCK_MARKER_RE = re.compile(r"\[\s*b\d+\s*\]")
_TAG_RE = re.compile(r"<[^>]+>")
_QUOTE_PREFIX_RE = re.compile(r"^\s*>\s*")
_LIST_PREFIX_RE = re.compile(r"^\s*(?:\d{1,4}[.)]\s+|[-*+]\s+|[•·]\s*)")
_HEADING_PREFIX_RE = re.compile(r"^\s*#{1,6}\s+")
_WHITESPACE_RE = re.compile(r"\s+")
# Digits and letters form separate tokens so "200g" matches "200 g".
_WORD_RE = re.compile(r"\d+|[^\W\d_]+")
_HEADING_ONLY_RE = re.compile(r"^#{1,6}\s+\S.*$")
_RULE_ONLY_RE = re.compile(r"^(?:[-*_]\s*){3,}$")
_TRUNCATION_SUFFIX = "[truncated]"


@dataclass(frozen=True)
class Block:
    """A paragraph-level chunk of the page; ``id`` is its position in the page."""

    id: int
    text: str


def _strip_line_prefixes(line: str) -> str:
    for pattern in (_QUOTE_PREFIX_RE, _LIST_PREFIX_RE, _HEADING_PREFIX_RE):
        line = pattern.sub("", line, count=1)
    return line


def normalize(text: str) -> str:
    """Reduce ``text`` to a comparison key.

    Markdown markers, block markers, list bullets, HTML tags and typographic
    characters are dropped, whitespace is collapsed and the result is case-folded,
    so a quote copied from the rendered markdown still matches the source.
    """

    if not text:
        return ""
    text = unescape(text).translate(TYPOGRAPHIC)
    text = _IMAGE_RE.sub(" ", text)
    text = _LINK_RE.sub(r"\1", text)
    text = _BLOCK_MARKER_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = "\n".join(_strip_line_prefixes(line) for line in text.splitlines())
    text = text.translate(_MARKUP_CHARS)
    text = unicodedata.normalize("NFKC", text)
    return _WHITESPACE_RE.sub(" ", text).strip().casefold()


def strip_markdown(text: str) -> str:
    """Drop the markdown syntax from a quote (emphasis, links, bullets) and keep its words.

    Applied to the lines that reach the output; the grounding checks run on the raw
    markdown before that.
    """

    if not text:
        return ""
    text = _IMAGE_RE.sub(" ", unescape(text))
    text = _LINK_RE.sub(r"\1", text)
    text = _BLOCK_MARKER_RE.sub(" ", text)
    text = _TAG_RE.sub(" ", text)
    text = "\n".join(_strip_line_prefixes(line) for line in text.splitlines())
    text = text.translate(_MARKUP_CHARS)
    return _WHITESPACE_RE.sub(" ", text).strip()


def content_tokens(text: str) -> list[str]:
    """Words and numbers of ``text``; single letters (units like ``g``) are dropped."""

    tokens: list[str] = _WORD_RE.findall(normalize(text))
    return [token for token in tokens if len(token) > 1 or token.isdigit()]


def extractive_ratio(text: str, evidence: str) -> float:
    """Share of ``text`` tokens that also occur in ``evidence``.

    A trimmed sentence scores 1.0; every word the model added lowers the score.
    """

    tokens = content_tokens(text)
    if not tokens:
        return 0.0
    available = Counter(content_tokens(evidence))
    covered = sum(min(count, available[token]) for token, count in Counter(tokens).items())
    return covered / len(tokens)


def is_extractive(text: str, evidence: str, *, threshold: float = EXTRACTIVE_THRESHOLD) -> bool:
    """True when ``text`` is essentially a selection of the words of ``evidence``."""

    return extractive_ratio(text, evidence) >= threshold


def is_grounded(evidence: str, source: str) -> bool:
    """True when ``evidence`` appears verbatim in ``source`` (after normalization)."""

    quote = normalize(evidence)
    return bool(quote) and quote in normalize(source)


def contains_truncation(text: str) -> bool:
    """True when Lightpanda cut the page at ``max_bytes``."""

    return text.rstrip().endswith(_TRUNCATION_SUFFIX)


def split_blocks(markdown: str) -> list[Block]:
    """Split the page markdown into numbered blocks separated by blank lines.

    A block made of a heading alone (``## Ingredients``) is merged into the block
    that follows it, so the heading travels with its list. Empty blocks, horizontal
    rules and image-only blocks are dropped.
    """

    blocks: list[Block] = []
    pending_heading = ""

    for raw in re.split(r"\n\s*\n", markdown.replace("\r\n", "\n")):
        stripped = raw.strip()
        if not stripped or _RULE_ONLY_RE.match(stripped) or not normalize(stripped):
            continue
        if len(stripped.splitlines()) == 1 and _HEADING_ONLY_RE.match(stripped):
            pending_heading = f"{pending_heading}\n{stripped}" if pending_heading else stripped
            continue
        if pending_heading:
            stripped = f"{pending_heading}\n{stripped}"
            pending_heading = ""
        blocks.append(Block(len(blocks), stripped))

    if pending_heading:
        blocks.append(Block(len(blocks), pending_heading))
    return blocks


def format_block_previews(
    blocks: Iterable[Block],
    *,
    max_per_block: int = PREVIEW_CHARS_PER_BLOCK,
    max_total: int = PREVIEW_TOTAL_CHARS,
) -> str:
    """One line per block, ``[b<id>] first words...``, small enough to locate the recipe.

    When the page is very long the per-block preview shrinks so that every block
    still appears: a recipe hidden in the tail must stay findable.
    """

    block_list = list(blocks)
    if not block_list:
        return ""
    per_block = max_per_block
    overhead = 12
    if len(block_list) * (per_block + overhead) > max_total:
        per_block = max(12, max_total // len(block_list) - overhead)

    lines: list[str] = []
    for block in block_list:
        preview = _WHITESPACE_RE.sub(" ", block.text).strip()
        if len(preview) > per_block:
            preview = preview[:per_block].rstrip() + "..."
        lines.append(f"[b{block.id}] {preview}")
    return "\n".join(lines)


def format_selected_blocks(blocks: Iterable[Block], ids: Iterable[int]) -> str:
    """The full text of the chosen blocks, in page order, with their ``[b<id>]`` markers."""

    wanted = set(ids)
    return "\n\n".join(f"[b{block.id}] {block.text}" for block in blocks if block.id in wanted)
