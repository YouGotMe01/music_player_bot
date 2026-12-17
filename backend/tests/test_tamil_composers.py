"""Unit tests for Wikipedia Tamil music director list parsing and track matching."""

from app.services.tamil_composers import (
    WIKIPEDIA_TAMIL_DIRECTORS,
    parse_wikipedia_directors_wikitext,
    resolve_song_composers,
)


def test_parse_wikipedia_wikitext_extracts_clean_names():
    sample = """
* [[A. R. Rahman]]
* [[Bharani (composer)|Bharani]]
* [[Ilayaraaja]]
* [[Manoj–Gyan|Manoj-Gyan]]
* [[Sam CS]]
"""
    parsed = parse_wikipedia_directors_wikitext(sample)
    assert parsed == ["A. R. Rahman", "Bharani", "Ilayaraaja", "Manoj-Gyan", "Sam CS"]
    assert "Anirudh Ravichander" in WIKIPEDIA_TAMIL_DIRECTORS
    assert "Yuvan Shankar Raja" in WIKIPEDIA_TAMIL_DIRECTORS


def test_resolve_song_composers_handles_aliases_and_boundaries():
    assert resolve_song_composers(
        artist="Anirudh Ravichander, Arunraja Kamaraj",
        filename="Ala_Bolelo.mp3",
    ) == ["Anirudh Ravichander"]

    assert resolve_song_composers(
        artist="A.R. Rahman, Shreya Ghoshal",
        filename="Munbe_Vaa.mp3",
    ) == ["A. R. Rahman"]

    assert resolve_song_composers(
        artist="D. Imman, Dholak Gana Jagan",
    ) == ["D. Imman"]

    assert resolve_song_composers(
        artist="Ilaiyaraaja",
    ) == ["Ilayaraaja"]

    # Longest match consumes "Srikanth Deva" so "Deva" is not double-matched
    assert resolve_song_composers(artist="Srikanth Deva") == ["Srikanth Deva"]
    # Longest match consumes "Karthik Raja" so "Karthik" is not double-matched
    assert resolve_song_composers(artist="Karthik Raja") == ["Karthik Raja"]

    # Explicit composer takes precedence over singer artist tags
    assert resolve_song_composers(
        composer="G.V. Prakash",
        artist="Sid Sriram, Saindhavi",
    ) == ["G. V. Prakash Kumar"]

    # Single-letter composer 'K' only matches explicit composer, never random initials
    assert resolve_song_composers(artist="K, Unknown") == []
    assert resolve_song_composers(composer="K") == ["K"]
