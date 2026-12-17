"""Canonical list and matching rules for Tamil film music directors from Wikipedia.

Source: https://en.wikipedia.org/wiki/List_of_Tamil_music_directors
"""

from __future__ import annotations

import logging
import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

WIKIPEDIA_TAMIL_DIRECTORS_API_URL = (
    "https://en.wikipedia.org/w/api.php"
    "?action=parse&page=List_of_Tamil_music_directors&prop=wikitext&format=json"
)

# Canonical composer names fetched from https://en.wikipedia.org/wiki/List_of_Tamil_music_directors
WIKIPEDIA_TAMIL_DIRECTORS: Tuple[str, ...] = (
    "A. M. Rajah",
    "A. R. Rahman",
    "A. R. Reihana",
    "Anirudh Ravichander",
    "Aruldev",
    "Bharani",
    "Bharathwaj",
    "Bhavatharini",
    "Black Pandi",
    "C. Sathya",
    "D. Imman",
    "Darbuka Siva",
    "Deva",
    "Devan Ekambaram",
    "Dharan Kumar",
    "Dhina",
    "G. V. Prakash Kumar",
    "Gangai Amaren",
    "Ghibran",
    "Harris Jayaraj",
    "Hiphop Tamizha",
    "Ilayaraaja",
    "James Vasanthan",
    "Jassie Gift",
    "Joshua Sridhar",
    "Justin Prabhakaran",
    "K",
    "K. Bhagyaraj",
    "K. V. Mahadevan",
    "Karthik",
    "Karthik Raja",
    "Karunaas",
    "Kuralarasan",
    "Leon James",
    "M. M. Keeravani",
    "M. S. Viswanathan",
    "Manoj-Gyan",
    "N. R. Raghunanthan",
    "Nivas Prasanna",
    "Pravin Mani",
    "Premji Amaren",
    "R. P. Patnaik",
    "Raj-Koti",
    "Raleigh Rajan",
    "S. A. Rajkumar",
    "Sai Abhyankkar",
    "Salil Chowdhry",
    "Sam CS",
    "Santhosh Dhayanidhi",
    "Santhosh Narayanan",
    "Sean Roldan",
    "Shankar Mahadevan",
    "Shankar-Ganesh",
    "Sid Sriram",
    "Siddharth Vipin",
    "Silambarasan",
    "Simon K. King",
    "Sirpi",
    "Srikanth Deva",
    "Srinivas",
    "Sundar C. Babu",
    "T. M. Soundararajan",
    "T. Rajendar",
    "Thaman",
    "Vidyasagar",
    "Vijay Antony",
    "Vivek-Mervin",
    "Yuvan Shankar Raja",
    "ofRo",
)

# Common tag/filename aliases mapping to canonical Wikipedia director names above
COMPOSER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "A. M. Rajah": ("AM Rajah", "A M Rajah"),
    "A. R. Rahman": ("AR Rahman", "A R Rahman", "A.R.Rahman", "Allah Rakha Rahman"),
    "A. R. Reihana": ("AR Reihana", "A R Reihana"),
    "Anirudh Ravichander": ("Anirudh",),
    "Bharathwaj": ("Bharadwaj",),
    "C. Sathya": ("C Sathya",),
    "D. Imman": ("D Imman", "Imman"),
    "Dharan Kumar": ("Dharan",),
    "G. V. Prakash Kumar": (
        "GV Prakash Kumar",
        "G V Prakash Kumar",
        "G. V. Prakash",
        "GV Prakash",
        "G V Prakash",
    ),
    "Gangai Amaren": ("Gangai Amaran",),
    "Ghibran": ("M. Ghibran", "M Ghibran"),
    "Harris Jayaraj": ("Harris Jeyaraj",),
    "Hiphop Tamizha": ("Hip Hop Tamizha", "Hip Hop Thamizha", "Hiphop Thamizha"),
    "Ilayaraaja": ("Ilaiyaraaja", "Ilayaraja", "Ilaiyaraja"),
    "Jassie Gift": ("Jessie Gift",),
    "K. Bhagyaraj": ("K Bhagyaraj", "Bhagyaraj"),
    "K. V. Mahadevan": ("KV Mahadevan", "K V Mahadevan"),
    "Karunaas": ("Karunas",),
    "M. M. Keeravani": ("MM Keeravani", "M M Keeravani", "Marakathamani"),
    "M. S. Viswanathan": (
        "MS Viswanathan",
        "M S Viswanathan",
        "Viswanathan-Ramamoorthy",
    ),
    "N. R. Raghunanthan": ("NR Raghunanthan", "N R Raghunanthan"),
    "Nivas Prasanna": ("Nivas K. Prasanna", "Nivas K Prasanna"),
    "Pravin Mani": ("Praveen Mani",),
    "Premji Amaren": ("Premgi Amaren", "Premgi Amaran", "Premji Amaran"),
    "R. P. Patnaik": ("RP Patnaik", "R P Patnaik"),
    "Raleigh Rajan": ("Rajan Somasundaram",),
    "S. A. Rajkumar": ("SA Rajkumar", "S A Rajkumar"),
    "Sai Abhyankkar": ("Sai Abhyankar",),
    "Salil Chowdhry": ("Salil Chowdhury", "Salil Chaudhari"),
    "Sam CS": ("Sam C. S.", "Sam C S", "Sam C.S."),
    "Shankar-Ganesh": ("Shankar Ganesh",),
    "Silambarasan": ("Simbu", "Silambarasan TR"),
    "Simon K. King": ("Simon K King", "Simon King"),
    "Sundar C. Babu": ("Sundar C Babu",),
    "T. M. Soundararajan": ("TM Soundararajan", "T M Soundararajan"),
    "T. Rajendar": ("T Rajendar", "T. Rajendhar", "T Rajendhar"),
    "Thaman": ("Thaman S", "S. Thaman", "S Thaman", "S. S. Thaman", "SS Thaman"),
    "Vivek-Mervin": ("Vivek Mervin",),
    "Yuvan Shankar Raja": ("Yuvan",),
}

_PLACEHOLDERS = {
    "unknown",
    "unknown artist",
    "unknown composer",
    "various artists",
    "various",
    "n/a",
    "na",
    "none",
}


def normalize_match_text(text: str) -> str:
    """Normalize punctuation, dots, and dashes into single-spaced lowercase tokens."""
    cleaned = re.sub(r"[.\u2013\u2014_\-]+", " ", text)
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip().casefold()


def parse_wikipedia_directors_wikitext(wikitext: str) -> List[str]:
    """Extract bulleted composer display names from the Wikipedia list wikitext."""
    names: List[str] = []
    seen: set[str] = set()
    for raw_line in wikitext.splitlines():
        line = raw_line.strip()
        if not line.startswith("*"):
            continue
        link_match = re.search(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", line)
        if not link_match:
            continue
        display = (link_match.group(2) or link_match.group(1)).strip()
        display = re.sub(r"\s*\([^)]*\)$", "", display).strip()
        display = display.replace("\u2013", "-").replace("\u2014", "-")
        if not display or display.casefold() in seen:
            continue
        seen.add(display.casefold())
        names.append(display)
    return names


class DirectorMatcher:
    """Longest-match token-boundary detector for Tamil music directors."""

    def __init__(self, canonical_names: Sequence[str]) -> None:
        canonical_by_fold: Dict[str, str] = {}
        for name in canonical_names:
            norm = normalize_match_text(name)
            if norm and norm not in canonical_by_fold:
                canonical_by_fold[norm] = name

        patterns: List[Tuple[str, str, re.Pattern[str]]] = []
        for canonical in canonical_by_fold.values():
            variants = [canonical, *COMPOSER_ALIASES.get(canonical, ())]
            for variant in variants:
                norm_variant = normalize_match_text(variant)
                if not norm_variant:
                    continue
                # Require >=2 characters for artist/filename scanning; single-char ("K") handled separately
                if len(norm_variant) < 2:
                    continue
                regex = re.compile(rf"(?<![a-z0-9]){re.escape(norm_variant)}(?![a-z0-9])")
                patterns.append((norm_variant, canonical, regex))

        # Match multi-word / longer names before shorter tokens (e.g. "Srikanth Deva" before "Deva")
        patterns.sort(key=lambda item: (-len(item[0]), item[1]))
        self._patterns = patterns
        self._exact_single_char = {
            normalize_match_text(name): name
            for name in canonical_by_fold.values()
            if len(normalize_match_text(name)) == 1
        }

    def match_text(self, text: Optional[str], *, allow_single_char: bool = False) -> List[str]:
        if not text:
            return []
        norm = normalize_match_text(text)
        if not norm or norm in _PLACEHOLDERS:
            return []

        if allow_single_char and norm in self._exact_single_char:
            return [self._exact_single_char[norm]]

        matched: List[str] = []
        seen: set[str] = set()
        remaining = norm
        for _variant, canonical, regex in self._patterns:
            if regex.search(remaining):
                if canonical not in seen:
                    matched.append(canonical)
                    seen.add(canonical)
                # Blank out consumed spans so shorter names inside a longer name don't false-match
                remaining = regex.sub(" ", remaining)
        return matched


_DEFAULT_MATCHER = DirectorMatcher(WIKIPEDIA_TAMIL_DIRECTORS)


def build_director_matcher(extra_names: Iterable[str] = ()) -> DirectorMatcher:
    combined = list(WIKIPEDIA_TAMIL_DIRECTORS)
    seen = {normalize_match_text(n) for n in combined}
    for name in extra_names:
        norm = normalize_match_text(name)
        if norm and norm not in seen:
            combined.append(name)
            seen.add(norm)
    return DirectorMatcher(combined)


def resolve_song_composers(
    *,
    composer: Optional[str] = None,
    artist: Optional[str] = None,
    filename: Optional[str] = None,
    matcher: Optional[DirectorMatcher] = None,
) -> List[str]:
    """Resolve matching composer playlist display names for a track.

    Priority:
    1. Explicit `composer` tag matched against Wikipedia directors (or cleaned custom composer tag).
    2. `artist` / Telegram performer matched against Wikipedia Tamil directors.
    3. `filename` matched against Wikipedia Tamil directors.
    """
    active_matcher = matcher or _DEFAULT_MATCHER

    if composer:
        cleaned_comp = re.sub(r"\s+", " ", composer).strip(" -|:\t\r\n")
        if cleaned_comp and cleaned_comp.casefold() not in _PLACEHOLDERS:
            wiki_hits = active_matcher.match_text(cleaned_comp, allow_single_char=True)
            if wiki_hits:
                return wiki_hits
            return [cleaned_comp]

    if artist:
        artist_hits = active_matcher.match_text(artist, allow_single_char=False)
        if artist_hits:
            return artist_hits

    if filename:
        stem = filename.rsplit(".", 1)[0]
        fn_hits = active_matcher.match_text(stem, allow_single_char=False)
        if fn_hits:
            return fn_hits

    return []


async def refresh_tamil_directors_from_wikipedia(timeout: float = 8.0) -> List[str]:
    """Fetch Tamil music director names live from Wikipedia, falling back safely if unreachable."""
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "IsaiminiMusicPlayer/1.0"},
        ) as client:
            resp = await client.get(WIKIPEDIA_TAMIL_DIRECTORS_API_URL)
            resp.raise_for_status()
            payload = resp.json()
            wikitext = payload.get("parse", {}).get("wikitext", {}).get("*", "")
            parsed = parse_wikipedia_directors_wikitext(wikitext)
            if parsed:
                return parsed
    except Exception as exc:
        logger.debug("Using built-in Wikipedia Tamil director list (live fetch skipped: %s)", exc)
    return list(WIKIPEDIA_TAMIL_DIRECTORS)
