"""Shared episode-title normalization.

This is the SINGLE source of truth for how titles are normalized across the
project. The Megaphone registry sync (pullers/megaphone_api.py) writes
episodes.normalized_title with it, and the episode matcher (pullers/matcher.py,
T1.6) MUST use the same function so that Spotify's ID-less export rows
normalize identically to the registry — otherwise cross-platform matching
silently degrades.

Rules (solution.md §Application Data Models, episodes.normalized_title):
  1. strip a leading "NNN. " episode-number prefix (digits + dot + spaces)
  2. lowercase
  3. collapse every run of punctuation/whitespace into a single space,
     trimming the ends

Deliberately dependency-free (stdlib `re` only): the matcher and any future
puller can import it without dragging in HTTP or DB code.
"""

from __future__ import annotations

import re

# A prefix is ONLY digits followed by a dot at the very start ("484. The Key").
# A bare leading number without a dot ("9 Questions...") is real title content.
_EPISODE_NUMBER_PREFIX = re.compile(r"^\d+\.\s*")

# Any run of characters that are not letters/digits (Unicode-aware, so "café"
# survives) collapses to one space. Underscore is treated as punctuation too.
_PUNCTUATION_OR_WHITESPACE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_title(title: str) -> str:
    """Normalize an episode title for cross-platform identity matching.

    >>> normalize_title("484. The Key to Gary Keller's Extraordinary Success")
    'the key to gary keller s extraordinary success'
    """
    without_prefix = _EPISODE_NUMBER_PREFIX.sub("", title)
    lowered = without_prefix.lower()
    return _PUNCTUATION_OR_WHITESPACE.sub(" ", lowered).strip()
