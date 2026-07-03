"""T1.5 tests for pullers/normalize.py — shared title normalization.

The rules come from solution.md §Application Data Models:
    normalizedTitle(): strip "^\\d+\\.\\s*" prefix, lowercase,
    collapse punctuation/whitespace

This module is the single source of truth for title normalization: the
Megaphone registry sync writes episodes.normalized_title with it, and the
episode matcher (T1.6) must import the SAME function so Spotify's ID-less
rows normalize identically. Keep it dependency-free.

Fixture titles below are REAL titles from data/samples/ exports and the live
Megaphone API (probed 2026-07-02).
"""

from pullers.normalize import normalize_title


class TestPrefixStripping:
    def test_strips_episode_number_prefix(self) -> None:
        assert normalize_title("484. The Key") == "the key"

    def test_strips_zero_prefix_from_real_first_episode(self) -> None:
        # Real title of the oldest episode in the Megaphone registry.
        title = (
            "0. The ONE Thing: The Surprisingly Simple Truth"
            " Behind Extraordinary Results"
        )
        assert normalize_title(title) == (
            "the one thing the surprisingly simple truth behind extraordinary results"
        )

    def test_title_without_prefix_is_untouched(self) -> None:
        # Real title of the newest episode (API titles drop the prefix).
        assert normalize_title(
            "Change Your Relationship with The Gap (In Business and in Life)"
        ) == "change your relationship with the gap in business and in life"

    def test_only_leading_number_dot_space_is_a_prefix(self) -> None:
        # A number elsewhere in the title must survive.
        assert normalize_title("485. 9 Questions Top Performers Ask") == (
            "9 questions top performers ask"
        )

    def test_number_without_dot_is_not_a_prefix(self) -> None:
        assert normalize_title("9 Questions Top Performers Ask") == (
            "9 questions top performers ask"
        )


class TestPunctuationAndWhitespace:
    def test_curly_apostrophe_collapses_like_straight(self) -> None:
        # Real Megaphone CSV title uses a curly apostrophe; Spotify's export
        # may use a straight one — both must normalize identically.
        curly = normalize_title(
            "484. The Key to Gary Keller’s Extraordinary Success"
        )
        straight = normalize_title(
            "484. The Key to Gary Keller's Extraordinary Success"
        )
        assert curly == straight == "the key to gary keller s extraordinary success"

    def test_punctuation_runs_collapse_to_single_space(self) -> None:
        assert normalize_title("Beyond Goal-Setting: Success!!") == (
            "beyond goal setting success"
        )

    def test_whitespace_runs_and_edges_collapse(self) -> None:
        # Real CSV row 488 has a trailing space.
        assert normalize_title("488. The Hidden Cost of Being ") == (
            "the hidden cost of being"
        )
        assert normalize_title("  Two   Words  ") == "two words"

    def test_accented_letters_survive(self) -> None:
        assert normalize_title("Café Culture") == "café culture"


class TestEdgeCases:
    def test_lowercases(self) -> None:
        assert normalize_title("THE ONE THING") == "the one thing"

    def test_all_punctuation_title_normalizes_to_empty(self) -> None:
        assert normalize_title("...!!!") == ""

    def test_pure_number_title_with_prefix_form(self) -> None:
        # "123. " with nothing after: prefix stripped, nothing remains.
        assert normalize_title("123. ") == ""
