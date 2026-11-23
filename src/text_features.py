"""Text and pattern features (tested in tests/test_text_features.py).

Owner: Scraping & text lead.

Everything that reads meaning out of free text lives here so it can be unit-tested:
  * parse_score()          "4–0", "3–0[a]", "—"  -> (home_goals, away_goals, note)
  * strip_footnotes()      removes [a], [1], [note 2], daggers, asterisks
  * is_arabic() / normalize_arabic()   Arabic club names from TheSportsDB alternates
  * normalize_team_name()  lower-case, accents/punctuation removed, abbreviations expanded,
                           stopwords (fc, sc, al, el, the ...) dropped -> key for fuzzy matching
  * similarity()           0..1 fuzzy score used for team-name matching
  * season helpers         "1617" -> "2016-17", "2021–22" -> "2021-22"
"""
from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

def _text(x) -> str:
    """str(x), but '' for None / NaN / pandas NA (missing values never become 'nan')."""
    if x is None:
        return ""
    t = str(x)
    return "" if t in {"nan", "<NA>", "None", "NaT"} else t


# ------------------------------------------------------------------ scores
# A results-grid cell: digits, a dash of any kind, digits, optional footnote.
# Wikipedia uses the en dash (U+2013); we also accept '-', U+2012, U+2014, U+2212.
SCORE_RE = re.compile(r"^\s*(\d{1,2})\s*[\u2012\u2013\u2014\u2212-]\s*(\d{1,2})\s*(?:\[(\w+)\])?\s*$")
DIAGONAL_RE = re.compile(r"^\s*[\u2014\u2013-]+\s*$")   # "—" in the cell where a team meets itself
FOOTNOTE_RE = re.compile(r"\[(?:[a-z]|\d+|note \d+|nb \d+)\]|[\u2020\u2021*]", re.IGNORECASE)


def parse_score(cell) -> tuple[int, int, str] | None:
    """Return (home_goals, away_goals, footnote) or None when the cell holds no score."""
    m = SCORE_RE.match(_text(cell))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), (m.group(3) or "")


def classify_grid_cell(cell) -> str:
    """'score', 'diagonal' (team vs itself), 'empty' (not played) or 'unparsed'."""
    text = _text(cell).strip()
    if text == "":
        return "empty"
    if DIAGONAL_RE.match(text):
        return "diagonal"
    if parse_score(text) is not None:
        return "score"
    return "unparsed"


def strip_footnotes(text) -> str:
    return re.sub(r"\s{2,}", " ", FOOTNOTE_RE.sub("", _text(text))).strip()


# ------------------------------------------------------------------ Arabic
ARABIC_RE = re.compile(r"[\u0600-\u06ff\u0750-\u077f\u08a0-\u08ff]")
ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u0652\u0670\u0640]")  # harakat, superscript alef, tatweel
BIDI_MARKS_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069]")  # invisible direction marks


def is_arabic(text) -> bool:
    """True when the text is written mainly in Arabic script."""
    letters = [c for c in _text(text) if c.isalpha()]
    if not letters:
        return False
    return sum(bool(ARABIC_RE.match(c)) for c in letters) / len(letters) >= 0.5


def normalize_arabic(text) -> str:
    """Remove diacritics and tatweel; unify alef forms, yaa/alef maqsura, taa marbuta."""
    t = BIDI_MARKS_RE.sub("", ARABIC_DIACRITICS_RE.sub("", _text(text)))
    t = re.sub("[إأآٱ]", "ا", t)
    t = t.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def split_alternate_names(cell) -> list[str]:
    """TheSportsDB packs several alternate names in one comma-separated cell."""
    text = _text(cell)
    if text.strip().lower() in {"", "null"}:
        return []
    return [p.strip() for p in re.split(r"[,،;/]", text) if p.strip()]


# ------------------------------------------------------------------ team names
ABBREVIATIONS = {
    "utd": "united", "nottm": "nottingham", "weds": "wednesday",
    "w": "west", "brom": "bromwich", "pal": "palace", "intl": "international",
}
FIRST_TOKEN_ABBREVIATIONS = {"man": "manchester"}   # 'Man United' but not e.g. 'Isle of Man'
STOPWORDS = {"fc", "sc", "afc", "cf", "club", "the", "of", "and", "al", "el", "sporting",
             "football", "egypt", "egyptian"}


def normalize_team_name(name) -> str:
    """Key used for fuzzy matching, e.g. "Nott'm Forest" -> "nottingham forest",
    "Tala'ea El Gaish" -> "talaea gaish", "Man Utd" -> "manchester united"."""
    text = _text(name)
    if is_arabic(text):
        return normalize_arabic(text)
    text = strip_footnotes(text)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = text.lower().replace("&", " and ")
    text = re.sub(r"['’`]", "", text)          # Tala'ea -> talaea, Nott'm -> nottm
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = text.split()
    if tokens and tokens[0] in FIRST_TOKEN_ABBREVIATIONS:
        tokens[0] = FIRST_TOKEN_ABBREVIATIONS[tokens[0]]
    tokens = [ABBREVIATIONS.get(t, t) for t in tokens]
    tokens = [t for t in tokens if t not in STOPWORDS]
    return " ".join(tokens)


def similarity(a, b) -> float:
    """Fuzzy score in [0, 1] between two team names.

    max of (1) character similarity of the normalised names, (2) the same on
    alphabetically sorted tokens (word order does not matter), and (3) a containment
    score when all words of the shorter name are inside the longer one:
    0.92 for two or more words ("west bromwich" in "west bromwich albion"),
    0.85 for a single word of 4+ letters ("hull" in "hull city") - deliberately in
    the review band, because one shared word can also be a different club."""
    na, nb = normalize_team_name(a), normalize_team_name(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = na.split(), nb.split()
    sort = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    small, big = (set(ta), set(tb)) if len(ta) <= len(tb) else (set(tb), set(ta))
    subset = 0.0
    if small <= big:
        if len(small) >= 2:
            subset = 0.92                      # strong: two shared words
        elif len(min(small, key=len)) >= 4:
            subset = 0.85                      # one shared word ('hull' in 'hull city'): review band
    
    return round(max(seq, sort, subset), 4)


def slugify(text) -> str:
    t = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", t.lower().replace("'", "")).strip("-")


# ------------------------------------------------------------------ seasons
def season_code_to_label(code: str) -> str:
    """football-data folder code '1617' -> '2016-17' (two-digit years expanded to 20xx)."""
    code = str(code).zfill(4)
    start = 2000 + int(code[:2])
    return f"{start}-{code[2:]}"


def wiki_title_to_label(title: str) -> str:
    """Wikipedia title '2021–22' (en dash) -> '2021-22'."""
    return re.sub(r"[‒–—−]", "-", str(title))


def season_start_year(label: str) -> int:
    return int(str(label)[:4])


def form_string(results: list[str], window: int) -> str:
    """Most recent `window` results, oldest first, e.g. ['W','D','L','W','W'] -> 'WDLWW'."""
    return "".join(results[-window:])
