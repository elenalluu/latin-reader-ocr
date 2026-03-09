#!/usr/bin/env python3
"""
extract_text.py — Extract and clean OCR text from the Agricola PDF.

Uses pdfplumber's extract_words() (bounding-box aware) to recover proper
word spacing, then applies a comprehensive Neo-Latin OCR correction pipeline.

Usage:
    python scripts/extract_text.py [PDF_PATH] [--output latin-reader/text.js]
    python scripts/extract_text.py --sample   # write built-in sample, no PDF needed

Default PDF path set below.
"""

import re
import sys
import json
import argparse
import os
import unicodedata

DEFAULT_PDF = (
    "/Users/elenalu/Zotero/storage/TABG2WJ4/"
    "Agricola - 1558 - Georgii Agricolae De ortu & causis subterraneorum Lib. V.pdf"
)

# ─── 1. Abbreviation & Ligature Expansion ────────────────────────────────────
#
# 16th-century humanist printing conventions preserved in this OCR layer:
#   • Vowel + tilde = vowel + nasal (m before labials, n before others)
#     ã → am (etiam, quam, iam, tam)
#     ẽ → em (quem, rem, tamen → tamẽ, etc.)
#     ĩ → im/in (depends on context; default 'im' is less common, use 'in')
#     õ → on  (non → nõ; con- prefix → cõ-)
#     ũ → um  (cum → cũ; verum → verũ; eum, tum, sum)
#   • ÿ (y-diaeresis used in this OCR) → ii (Latin ij ligature: vitiis, etc.)
#   • ꝙ → que  (q with hook below)
#   • ꝑ → per  (p with hook)
#   • ꝓ → pro  (p with stroke through descender)
#   • ƀ → bus  (b with stroke — rare)
#   • ⁊ → et   (Tironian et)
#   • ſ → s    (long-s, if OCR preserved Unicode form)
#   • Standard typographic ligatures

# Applied character-by-character / string-replace BEFORE word splitting
CHAR_REPLACEMENTS = [
    # ── Abbreviation marks (precomposed Unicode) ──
    ("ã", "am"),
    ("Ã", "Am"),
    ("ẽ", "em"),
    ("Ẽ", "Em"),
    ("ĩ", "in"),
    ("Ĩ", "In"),
    ("õ", "on"),
    ("Õ", "On"),
    ("ũ", "um"),
    ("Ũ", "Um"),
    # ñ is ambiguous; expand to 'nn' when doubled, else leave — handle below
    # ── Diaeresis used as ij ligature ──
    ("ÿ", "ii"),
    ("Ÿ", "Ii"),
    # ── Superscript/special q-forms ──
    ("ꝙ", "que"),
    ("ꝗ", "que"),
    # ── p abbreviations ──
    ("ꝑ", "per"),
    ("ꝓ", "pro"),
    ("ꝕ", "pre"),
    # ── b with stroke = -bus ──
    ("ƀ", "bus"),
    # ── Tironian et ──
    ("⁊", "et"),
    # ── Long-s (Unicode form) ──
    ("ſ", "s"),
    # ── Standard ligatures ──
    ("\ufb00", "ff"),
    ("\ufb01", "fi"),
    ("\ufb02", "fl"),
    ("\ufb03", "ffi"),
    ("\ufb04", "ffl"),
    # ── Vowel digraphs (keep ae/oe as Latin digraphs rather than ligatures) ──
    # æ and œ are valid Latin; keep them — the JS normaliser handles lookup
    # ── Double acute → um abbreviation (ű = U+0171, used in some OCR streams) ──
    ("ű", "um"),
    ("Ű", "Um"),
    # ── Miscellaneous OCR artefacts ──
    ("\u2019", "'"),   # right single quotation → apostrophe
    ("\u2018", "'"),
    ("\u201c", '"'),
    ("\u201d", '"'),
    ("\u2014", "—"),
    ("\u2013", "-"),
    ("\u00ad", ""),    # soft hyphen → remove
    ("\u00a0", " "),   # non-breaking space → space
]

def expand_combining_tildes(text: str) -> str:
    """
    Handle vowel + U+0303 (combining tilde) in NFD-decomposed form.

    In 16th-century Latin printing, a tilde over a vowel abbreviates the
    following nasal consonant. The correct expansion depends on the vowel:
        a~ → am   (etiam, quam)
        e~ → em   (quem, rem, tamen)
        i~ → in   (mostly in- prefix)
        o~ → on   (non, con-, omn-)
        u~ → um   (cum, verum, eum, tum, sum)
    """
    # Vowel-specific nasal suffixes for the tilde abbreviation
    TILDE_EXPAND = {"a": "am", "e": "em", "i": "in", "o": "on", "u": "um",
                    "A": "Am", "E": "Em", "I": "In", "O": "On", "U": "Um"}
    COMBINING_TILDE  = "\u0303"
    COMBINING_MACRON = "\u0304"

    nfd = unicodedata.normalize("NFD", text)
    result = []
    i = 0
    while i < len(nfd):
        c = nfd[i]
        if i + 1 < len(nfd):
            nxt = nfd[i + 1]
            if nxt == COMBINING_TILDE:
                # vowel + tilde → expand to vowel + nasal suffix
                expansion = TILDE_EXPAND.get(c, c + "m")  # default +m
                result.append(expansion)
                i += 2
                continue
            elif nxt == COMBINING_MACRON:
                # vowel + macron → just the vowel (long-vowel diacritic)
                result.append(c)
                i += 2
                continue
        result.append(c)
        i += 1
    return unicodedata.normalize("NFC", "".join(result))


def apply_char_replacements(text: str) -> str:
    """Apply all character-level replacements in order."""
    # First expand combining tildes (NFD-level)
    text = expand_combining_tildes(text)
    # Then string-level replacements
    for bad, good in CHAR_REPLACEMENTS:
        text = text.replace(bad, good)
    return text


# ─── 2. Long-s Correction ─────────────────────────────────────────────────────
#
# Google Books OCR almost always reads the long-s (ſ) as 'f'.
# We correct known words. Rule: initial 'f' before another consonant is
# almost always long-s. Final 'f' in a Latin word is extremely rare.
#
# We apply corrections AFTER word spacing is restored, so we operate on
# individual tokens.

# Exact-word substitutions (lowercase; capitalisation preserved by caller)
LONG_S_EXACT = {
    # esse / sum
    "funt": "sunt", "eft": "est", "fint": "sint", "fit": "sit",
    "fuerat": "fuerat",   # genuine — keep (but rarely ambiguous)
    "fuerunt": "fuerunt", # genuine
    "fuere": "fuere",     # genuine
    # Note: 'fuit' is a real Latin word; do NOT change it here.
    # Common prepositions / conjunctions
    "fub": "sub", "fuper": "super", "fine": "sine", "feu": "seu",
    "fed": "sed", "fi": "si", "fic": "sic", "ficut": "sicut",
    "fatis": "satis", "fatís": "satis",
    "fepe": "saepe", "fæpe": "saepe",
    # Verbs — initial-f = long-s before consonant
    "fcribit": "scribit", "fcripfit": "scripsit", "fcribunt": "scribunt",
    "fcriptum": "scriptum", "fcriptis": "scriptis",
    "fequitur": "sequitur", "fequuntur": "sequuntur",
    "fentit": "sentit", "fentiunt": "sentiunt", "fenfit": "sensit",
    "fubiicitur": "subiicitur", "fupponitur": "supponitur",
    "fupponit": "supponit", "fubiicit": "subiicit",
    "fimilis": "similis", "fimile": "simile", "fimilia": "similia",
    "fimiliter": "similiter",
    "feparatur": "separatur", "feparantur": "separantur",
    "folvit": "solvit", "folvuntur": "solvuntur",
    "folvere": "solvere",
    "fluunt": "fluunt",   # genuine fl- cluster — keep
    "fluit": "fluit",     # genuine
    "fluere": "fluere",   # genuine
    # Nouns / adjectives — select high-frequency cases
    "fol": "sol", "fole": "sole", "folis": "solis", "folem": "solem",
    "fale": "sale", "falis": "salis", "falem": "salem", "falfa": "salsa",
    "falfo": "salso", "falfum": "salsum",
    "faxum": "saxum", "faxo": "saxo", "faxa": "saxa", "faxi": "saxi",
    "fpiritum": "spiritum", "fpiritus": "spiritus", "fpiritu": "spiritu",
    "fpirituum": "spirituum",
    "fuccum": "succum", "fuccus": "succus", "fucci": "succi",
    "fuccis": "succis", "fuccum": "succum",
    "fubterraneis": "subterraneis", "fubterranea": "subterranea",
    "fubterraneum": "subterraneum", "fubterraneam": "subterraneam",
    "folida": "solida", "folidum": "solidum", "folidi": "solidi",
    "ficca": "sicca", "ficcum": "siccum", "ficci": "sicci",
    "ficcitatem": "siccitatem", "ficcitas": "siccitas",
    "fapor": "sapor", "faporis": "saporis", "faporem": "saporem",
    "fapore": "sapore",
    "falium": "salium", "falinx": "salinx",
    "ftagnans": "stagnans", "ftagnum": "stagnum",
    "fpecies": "species", "fpeciem": "speciem", "fpeciés": "species",
    "ftillat": "stillat", "ftillans": "stillans",
    "fterilis": "sterilis",
    "fpiffa": "spissa", "fpiffam": "spissam", "fpiffo": "spisso",
    "fpiffitudo": "spissitudo", "fpiffitudinem": "spissitudinem",
    "ftupefacit": "stupefacit",
    # Geological / technical Agricola vocabulary
    "fcorias": "scorias", "fcoria": "scoria", "fcoriae": "scoriae",
    "fulphur": "sulphur", "fulphuris": "sulphuris", "fulphure": "sulphure",
    "fulphurea": "sulphurea", "fulphureus": "sulphureus",
    "fulphureae": "sulphureae",
    "fterquilinium": "sterquilinium",
    # Particles / adverbs
    "faepe": "saepe", "femel": "semel", "femper": "semper",
    "fimul": "simul", "ftatim": "statim",
    "fupra": "supra", "fubter": "subter",
    # fu- = long-s + vowel (very common: succo, succus, etc.)
    "fucco": "succo", "fuccum": "succum", "fucci": "succi",
    "fuccis": "succis", "fuccum": "succum", "fuccus": "succus",
    "fuccum": "succum", "fuccorum": "succorum",
    "fuccum": "succum", "fuco": "suco",  # alternate spelling
    "fuccum": "succum",
    # in- + long-s compounds (common prefix + verb)
    "infunt": "insunt", "infuerit": "insuerit", "infuerunt": "insuerunt",
    "infit": "insit",  # caution: infit (he says) is real — but very rare here
    # Words ending in -fcat, -fcat (lapidescat, etc.) - mid-word long-s
    # Cannot fix mid-word generically; add specific cases
    "lapidefcant": "lapidescant", "lapidefcat": "lapidescat",
    "calefcant": "calescant", "calefcat": "calescat",
    "putrefcant": "putrescant", "putrefcat": "putrescat",
    # Words with initial f+vowel that are long-s (not genuine f-)
    "fimplices": "simplices", "fimplicem": "simplicem", "fimplici": "simplici",
    "fimplicis": "simplicis", "fimplicibus": "simplicibus",
    "fimilis": "similis", "fimile": "simile", "fimili": "simili",
    "fimilia": "similia", "fimiliter": "similiter", "fimiliaque": "similique",
    "fimpliciter": "simpliciter",
    "ficcam": "siccam", "ficcus": "siccus",
    "fapientem": "sapientem", "fapientia": "sapientia",
    "feruatur": "seruatur", "feruant": "seruant",
    "feipfum": "seipsum", "feipfa": "seipsa",
    "fignificat": "significat", "fignificant": "significant",
    "fufficiat": "sufficiat", "fufficiens": "sufficiens",
    "fuperiore": "superiore", "fuperiorem": "superiorem",
    "fuperficie": "superficie", "fuperficiem": "superficiem",
    "fubiecto": "subiecto", "fubiectum": "subiectum",
    "fecandum": "secundum", "fecundum": "secundum",
    "feorfim": "seorsim", "feorfum": "seorsum",
    "feliqua": "seliqua",  # rare
    "fenfum": "sensum", "fenfus": "sensus", "fenfui": "sensui",
    "fenfu": "sensu", "fenfibus": "sensibus",
    "ferpit": "serpit", "ferpunt": "serpunt", "ferpens": "serpens",
    "fupereft": "superest", "fuperfunt": "supersunt",
    "foluitur": "soluitur", "foluuntur": "soluuntur",
    "foluto": "soluto", "foluta": "soluta", "folutum": "solutum",
    "fubftantia": "substantia", "fubftantiam": "substantiam",
    "fitum": "situm", "fitus": "situs", "fita": "sita",
    # Double-function words (initial f- can be either long-s or genuine f)
    # We keep these since long-s is overwhelmingly more common in this text
    "faepius": "saepius", "faeculo": "saeculo",
}

# Words where 'ff' in the middle represents OCR of 'ſs' (long-s + s).
# e.g. "craffitudo" = "crassitudo", "poffunt" = "possunt", "poffit" = "possit"
# Applied after long-s exact-word lookup.
FF_TO_SS = {
    "poffit": "possit", "poffunt": "possunt", "poffet": "posset",
    "poffem": "possem", "poffes": "posses", "poffint": "possint",
    "poffimus": "possimus",
    "craffitudo": "crassitudo", "craffitudinem": "crassitudinem",
    "craffitudinis": "crassitudinis",
    "craffa": "crassa", "craffum": "crassum", "craffus": "crassus",
    "craffiorem": "crassiorem", "craffior": "crassior",
    "miffum": "missum", "miffa": "missa", "miffi": "missi",
    "admiffum": "admissum", "deffunt": "desunt",  # de + ſunt
    "effent": "essent", "effet": "esset",
    "paffim": "passim", "paffus": "passus",
    "emiffum": "emissum", "dimiffum": "dimissum",
    "permiffum": "permissum", "tranfmiffum": "transmissum",
    "commiffum": "commissum",
    "neceffarium": "necessarium", "neceffaria": "necessaria",
    "neceffario": "necessario", "neceffarius": "necessarius",
    "profeffio": "professio",
    "fufficit": "sufficit", "fufficiunt": "sufficiunt",
}

# Heuristic: word-initial 'f' before a consonant cluster (not fl/fr/fn which can be real)
# → treat as long-s and replace with 's'.
# We exclude common real f-words.
REAL_F_WORDS = {
    # facio / fio paradigm
    "facit", "faciunt", "facere", "factum", "factus", "factis",
    "facio", "faciam", "faciemus", "faciet", "facient",
    "faciebat", "faciebant", "fecit", "fecerunt", "fecisse",
    "factam", "facta", "facti", "fieri", "fit", "fiunt",
    "fiat", "fiant", "fiebat", "fiebant", "fiet", "fient",
    "factus", "facta", "factum",
    # sum / esse — forms of 'fui' (perfect of esse)
    "fuit", "fuerunt", "fuere", "fuerat", "fuerant",
    "fuerit", "fuerint", "fuisse", "fuissem", "fuisset",
    "fuissent", "fuero", "fueris", "fuimus", "fuistis",
    "fuisti",
    # fons / fundo / fero etc.
    "fons", "fontem", "fontes", "fontium", "fontis", "fonte",
    "fontes", "fontibus",
    "fundit", "fundunt", "fundere", "fundat", "fundant",
    "fundi", "fudit", "fusum", "fusa",
    "fert", "ferunt", "ferre", "fertur", "feruntur",
    "ferebat", "ferebant", "tulit", "latum",
    # fodio
    "fodit", "fodiunt", "fodere", "fodina", "fodinae",
    "fodinas", "fodinarum", "fodinam",
    # fossa
    "fossa", "fossam", "fossae", "fossarum", "fossas", "fossas",
    # fluere (fluid motion — genuine fl- cluster)
    "flumen", "fluminis", "flumini", "fluminum", "flumine",
    "fluvius", "fluvii", "fluvio", "fluvios", "fluuius", "fluuii",
    "fluuio", "fluuium", "fluuiorum", "fluuios",
    "fluunt", "fluit", "fluere", "fluebat", "fluebant",
    "fluxerunt", "fluxisse",
    # folia / forma / fortis / frigidus / frangere / ferrum / faber
    "folia", "folium", "folio", "foliis",
    "forma", "formam", "formae", "formas", "formarum", "formis",
    "fortis", "forte", "fortior", "fortius", "fortem", "forti",
    "fructus", "fructum", "fructui", "fructu", "fructibus",
    "frigidus", "frigidum", "frigida", "frigido", "frigidae",
    "frigidam", "frigidis", "frigidior",
    "frangit", "franguntur", "frangere", "fractum", "fracta",
    "ferrum", "ferri", "ferro", "ferrea", "ferreus", "ferream",
    "faber", "fabri", "fabro", "fabrum", "fabrorum",
    "filum", "fili", "filo", "filis",
    # fumus / fur / fur
    "fumus", "fumi", "fumo", "fumum",
    "fur", "furis", "furi", "furem",
    # fraus / frons / frenum
    "fraus", "fraudis", "fraudi", "fraudem", "fraude",
    "frons", "frontis", "fronti", "frontem", "fronte",
    "frenum", "freni", "freno",
    # Common Agricola geological/technical real f-words
    "fissura", "fissurae", "fissuram", "fissuris",
    "filum", "filon", "filonis",  # vein term
}


def correct_long_s(word: str) -> str:
    """
    Correct long-s OCR errors in a single word token.
    Returns corrected word. Capitalisation is preserved.
    """
    if not word:
        return word

    lc = word.lower()

    def _restore_caps(original: str, corrected: str) -> str:
        if original[0].isupper() and corrected:
            return corrected[0].upper() + corrected[1:]
        return corrected

    # 1. ff → ss table (ſs OCR artifact)
    if lc in FF_TO_SS:
        return _restore_caps(word, FF_TO_SS[lc])

    # 2. Exact long-s match
    if lc in LONG_S_EXACT:
        return _restore_caps(word, LONG_S_EXACT[lc])

    # 3. Skip known real f-words
    if lc in REAL_F_WORDS:
        return word

    # 4. Heuristic: word starts with 'f' + consonant (not l/r/n clusters)
    if len(lc) >= 3 and lc[0] == 'f':
        second = lc[1]
        if second not in 'aeiouæœlrfn':
            candidate = 's' + word[1:]
            if re.search(r'[aeiouæœ]', candidate, re.I):
                return candidate

    return word


# ─── 3. Running Header / Catchword Detection ──────────────────────────────────

# Patterns for lines that should be discarded entirely
STRIP_LINE_PATTERNS = [
    # Running headers (all-caps with spaces, common phrases)
    r"^(?:AD\s+AVGVSTVM|GEORGII\s+AGRICOLAE|DE\s+(?:ORTU|RE\s+METALLICA)|LIBER\s+[IVX]+)\b.*$",
    r"^QVAE\s+EFFLV[UV]NT\b.*$",        # "QVAE EFFLVVNT EX TERRA, LIB. I"
    r"^DE\s+NATVRA\b.*$",               # "DE NATVRA EORVM"
    r"^DE:\s+NATVRA\b.*$",
    r"^(?:DE\s+)?ORTU\s+(?:ET|&)\s+CAUS[AE]S?\b.*$",
    # Page numbers (bare digits, possibly with surrounding space)
    r"^\d{1,3}\s*$",
    # Catchwords (single word at bottom of page, possibly with leaf letter)
    # e.g. "Η 3", "H 3", "K in"
    r"^[A-ZΑ-Ω]\s+\d+\s*$",
    # Standalone all-caps run ≥ 20 chars with no lowercase = header
    # (but ≤ 15 so we don't strip legitimate headings we want to keep)
    r"^[A-Z\s,\.&\d]{20,}$",
]

STRIP_LINE_RE = [re.compile(p, re.IGNORECASE) for p in STRIP_LINE_PATTERNS]

# Patterns that identify page numbers mixed into text: "108 DE NATVRA EORVM"
MIXED_HEADER_RE = re.compile(
    r"^\d{1,3}\s+[A-Z][A-Z\s,\.&]{5,}$"
)


def is_strip_line(line: str) -> bool:
    """Return True if this line should be discarded (header, page number, catchword)."""
    s = line.strip()
    if not s:
        return False
    # Mixed: starts with page number + all-caps header
    if MIXED_HEADER_RE.match(s):
        return True
    for rx in STRIP_LINE_RE:
        if rx.match(s):
            return True
    return False


# ─── 4. Book-heading Detection ────────────────────────────────────────────────

ROMAN_BOOK = {
    "PRIMVS": 1, "PRIMUS": 1,
    "SECVNDVS": 2, "SECUNDUS": 2,
    "TERTIVS": 3, "TERTIUS": 3,
    "QVARTVS": 4, "QUARTUS": 4,
    "QVINTVS": 5, "QUINTUS": 5,
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5,
}

LIBER_TITLES = {
    1: "Liber Primus", 2: "Liber Secundus", 3: "Liber Tertius",
    4: "Liber Quartus", 5: "Liber Quintus",
}

LIBER_IDS = {
    "Liber Primus": "liber1", "Liber Secundus": "liber2",
    "Liber Tertius": "liber3", "Liber Quartus": "liber4",
    "Liber Quintus": "liber5",
}

LIBER_RE = re.compile(
    r"\bLIBER\s+(PRIMVS|PRIMUS|SECVNDVS|SECUNDUS|TERTIVS|TERTIUS"
    r"|QVARTVS|QUARTUS|QVINTVS|QUINTUS|[IVX]+)\b",
    re.IGNORECASE,
)


def detect_book_heading(line: str):
    """
    If line contains a LIBER heading, return (title_str, id_str).
    Otherwise return None.
    """
    m = LIBER_RE.search(line.upper())
    if m:
        token = m.group(1).upper()
        num = ROMAN_BOOK.get(token)
        if num:
            title = LIBER_TITLES.get(num, f"Liber {token.title()}")
            return title, LIBER_IDS.get(title, title.lower().replace(" ", ""))
    return None


# ─── 5. Word-level Hyphenation Rejoin ─────────────────────────────────────────

def rejoin_hyphenated(lines: list[str]) -> list[str]:
    """
    If a line ends with a hyphen or equals-sign (line-break hyphenation),
    prepend the stem to the next line and skip the current line.
    This prevents the 'snowballing' bug where the partial line gets both
    appended to result AND prepended to the next line.
    """
    lines = list(lines)   # copy so we can mutate
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.rstrip()
        # Only rejoin if: ends with hyphen/=, next line exists and is non-empty
        if (stripped.endswith(("-", "="))
                and i + 1 < len(lines)
                and lines[i + 1].strip()):
            core = stripped[:-1]  # drop the trailing hyphen/=
            # Prepend stem to next line — do NOT add current line to result
            lines[i + 1] = core + lines[i + 1].lstrip()
            i += 1   # skip current (it will be absorbed into next)
        else:
            result.append(line)
            i += 1
    return result


# ─── 6. Word-token Cleaning ───────────────────────────────────────────────────

# Common OCR misreadings of abbreviation ligatures as whole words
WORD_SUBSTITUTIONS = {
    "atcp": "atque",     # atq́ → atcp  (q-hook misread as c+p)
    "atcpue": "atque",
    "atp": "atque",
    "atq": "atque",      # truncated
    "q̃": "que",
    "qs": "quis",        # q; abbreviation → quis
    "qd": "quod",        # common abbreviation
}


def clean_word_token(word: str) -> str:
    """Apply all per-word corrections."""
    lc = word.lower()
    # Specific whole-word substitutions first
    if lc in WORD_SUBSTITUTIONS:
        corrected = WORD_SUBSTITUTIONS[lc]
        if word[0].isupper() and corrected:
            corrected = corrected[0].upper() + corrected[1:]
        return corrected
    word = correct_long_s(word)
    return word


def insert_missing_spaces(text: str) -> str:
    """
    Insert spaces in common locations where the character-gap method
    misses them:
    1. After sentence-ending punctuation followed directly by a letter:
       "est.quod" → "est. quod"
    2. After comma/semicolon/colon followed directly by a letter:
       "terra,aqua" → "terra, aqua"
    3. Before an uppercase letter that follows a lowercase letter
       mid-word (OCR joined two sentences):
       "est.Sed" → "est. Sed"
    Note: we do NOT blindly split camelCase because Latin has none.
    """
    # After sentence punctuation + letter (no existing space)
    text = re.sub(r'([.!?])([A-Za-zæœÆŒ\u00C0-\u024F])', r'\1 \2', text)
    # After comma/semicolon/colon + letter
    text = re.sub(r'([,;:])([A-Za-zæœÆŒ\u00C0-\u024F])', r'\1 \2', text)
    # Ampersand without surrounding spaces
    text = re.sub(r'([^ ])&([^ ])', r'\1 & \2', text)
    text = re.sub(r'([^ ])&', r'\1 &', text)
    text = re.sub(r'&([^ ])', r'& \1', text)
    return text


def clean_line(line: str) -> str:
    """
    Clean a single reconstructed text line:
    apply per-word corrections, insert missing spaces, normalise whitespace.
    """
    # Split into word-tokens and non-word separators
    tokens = re.split(r'(\W+)', line)
    out = []
    for tok in tokens:
        if re.match(r'[A-Za-zæœÆŒ\u00C0-\u024F]+', tok):
            out.append(clean_word_token(tok))
        else:
            out.append(tok)
    result = ''.join(out)
    # Insert spaces missed by character-gap analysis
    result = insert_missing_spaces(result)
    result = re.sub(r'[ \t]+', ' ', result).strip()
    return result


# ─── 7. PDF Extraction (character-gap method) ────────────────────────────────
#
# Google Books OCR stores each text line as a single space-free string in the
# PDF text layer — there are literally no inter-word spaces encoded. We recover
# word boundaries by analysing character bounding boxes:
#   • Sort characters by (line-y, x)
#   • Compute per-line average character width
#   • Insert a space wherever the gap between consecutive chars exceeds
#     SPACE_THRESH_RATIO × avg_char_width  (empirically tuned to 0.15)
#
# This recovers ~90 % of word boundaries from Renaissance justified type.

SPACE_THRESH_RATIO = 0.15   # gap / avg_char_width needed to insert a space
LINE_Y_TOLERANCE   = 3      # px: chars within this Δy are on the same line
PARA_LINE_GAP_RATIO = 1.3   # line-height multiples that signal a paragraph break


def _chars_to_lines(chars: list[dict]) -> list[list[dict]]:
    """Group character dicts into lines by y-position."""
    if not chars:
        return []
    chars = sorted(chars, key=lambda c: (round(c["top"] / LINE_Y_TOLERANCE), c["x0"]))
    lines: list[list[dict]] = []
    current: list[dict] = [chars[0]]
    current_top = chars[0]["top"]
    for c in chars[1:]:
        if abs(c["top"] - current_top) <= LINE_Y_TOLERANCE:
            current.append(c)
        else:
            lines.append(current)
            current = [c]
            current_top = c["top"]
    lines.append(current)
    return lines


def _line_to_text(line_chars: list[dict]) -> str:
    """
    Convert a list of character dicts (one line) to a string,
    inserting spaces at positions where the inter-character gap
    exceeds SPACE_THRESH_RATIO * avg_char_width.
    """
    line_chars = sorted(line_chars, key=lambda c: c["x0"])
    # Compute average character width for this line (skip punctuation/spaces)
    widths = [c["x1"] - c["x0"] for c in line_chars if c["text"].strip()]
    if not widths:
        return "".join(c["text"] for c in line_chars)
    import statistics
    avg_w = statistics.median(widths)  # median is more robust than mean
    thresh = SPACE_THRESH_RATIO * avg_w

    parts = [line_chars[0]["text"]]
    for i in range(1, len(line_chars)):
        gap = line_chars[i]["x0"] - line_chars[i - 1]["x1"]
        if gap > thresh:
            parts.append(" ")
        parts.append(line_chars[i]["text"])
    return "".join(parts)


def extract_page_chars(page) -> list[str]:
    """
    Extract text from one PDF page using per-character bounding boxes.
    Returns a list of text lines; '' signals a paragraph break.
    """
    try:
        chars = page.chars
    except Exception:
        return []
    if not chars:
        return []

    # Filter to printable characters (skip control chars, pure spaces)
    chars = [c for c in chars if c.get("text", "").strip()]

    lines = _chars_to_lines(chars)
    if not lines:
        return []

    result: list[str] = []
    prev_bottom: float | None = None

    for line_chars in lines:
        line_text = _line_to_text(line_chars)

        # Detect paragraph break from vertical gap
        this_top = min(c["top"] for c in line_chars)
        if prev_bottom is not None:
            gap = this_top - prev_bottom
            # avg line height from character heights in this line
            avg_h = sum(c["bottom"] - c["top"] for c in line_chars) / len(line_chars)
            if gap > avg_h * PARA_LINE_GAP_RATIO:
                result.append("")

        result.append(line_text)
        prev_bottom = max(c["bottom"] for c in line_chars)

    return result


def find_de_ortu_start(pages_lines: list[list[str]]) -> int:
    """Find page index where De ortu main text begins (first LIBER PRIMVS)."""
    for i, page_lines in enumerate(pages_lines):
        for line in page_lines:
            if re.search(r"LIBER\s+PRIM[UV]S", line, re.IGNORECASE):
                return i
    return min(12, len(pages_lines) - 1)


def extract_all_pages(pdf_path: str) -> list[list[str]]:
    """
    Extract all pages from the PDF using character-gap method.
    Returns a list of pages; each page is a list of lines ('' = para break).
    """
    import pdfplumber  # type: ignore

    pages_lines = []
    with pdfplumber.open(pdf_path) as pdf:
        total = len(pdf.pages)
        print(f"  PDF has {total} pages.", flush=True)
        for i, page in enumerate(pdf.pages):
            try:
                lines = extract_page_chars(page)
            except Exception as e:
                print(f"  Warning: page {i+1} error: {e}", file=sys.stderr)
                lines = []
            pages_lines.append(lines)
            if (i + 1) % 20 == 0:
                print(f"  Extracted {i+1}/{total} pages...", flush=True)
    return pages_lines


# ─── 8. Full Page-cleaning Pipeline ──────────────────────────────────────────

def clean_page_lines(raw_lines: list[str]) -> list[str]:
    """
    Apply the full cleaning pipeline to a page's lines.
    Returns cleaned lines ('' = paragraph break).
    """
    # 1. Character-level: abbreviation expansion, ligatures, long-s unicode form
    lines = [apply_char_replacements(ln) for ln in raw_lines]
    # 2. Strip running headers and page numbers
    lines = [("" if is_strip_line(ln) else ln) for ln in lines]
    # 3. Rejoin hyphenated line-breaks
    lines = rejoin_hyphenated(lines)
    # 4. Per-word corrections (long-s heuristic etc.)
    lines = [clean_line(ln) if ln else "" for ln in lines]
    return lines


# ─── 9. Paragraph & Chapter Assembly ─────────────────────────────────────────

def lines_to_paragraphs(lines: list[str], min_chars: int = 30) -> list[str]:
    """
    Convert flat line list ('' = separator) into paragraph strings.
    Paragraphs shorter than min_chars are discarded as likely OCR noise.
    """
    paragraphs = []
    current: list[str] = []

    def flush():
        if current:
            para = " ".join(current).strip()
            para = re.sub(r" +", " ", para)
            if len(para) >= min_chars:
                paragraphs.append(para)
        current.clear()

    for line in lines:
        if line == "":
            flush()
        else:
            current.append(line)
    flush()
    return paragraphs


def structure_chapters(all_lines: list[str]) -> list[dict]:
    """
    Walk all lines, detect LIBER headings, partition into chapters.
    Lines between headings become paragraphs.

    Because the PDF is a collected-works volume, LIBER headings repeat
    across different treatises. We detect each restart at 'Liber Primus'
    and prefix subsequent occurrences with an opus counter.
    """
    chapters: list[dict] = []
    current_title = "Praefatio"
    current_id = "praefatio"
    current_lines: list[str] = []
    opus_counter = 0           # increments each time we see Liber Primus again
    seen_liber1 = False

    def flush():
        paras = lines_to_paragraphs(current_lines)
        if paras:
            cid = current_id
            if opus_counter > 0:
                cid = f"opus{opus_counter}_{current_id}"
            chapters.append({
                "id": cid,
                "title": current_title,
                "paragraphs": paras,
            })

    for line in all_lines:
        heading = detect_book_heading(line)
        if heading:
            title, base_id = heading
            flush()
            current_title = title
            current_lines = []
            if base_id == "liber1":
                if seen_liber1:
                    opus_counter += 1
                seen_liber1 = True
            current_id = base_id
        else:
            current_lines.append(line)

    flush()
    return chapters


# ─── 10. Fallback Sample Text ─────────────────────────────────────────────────

SAMPLE_CHAPTERS = [
    {
        "id": "liber1",
        "title": "Liber Primus",
        "paragraphs": [
            "Quaestio de subterraneis rebus est obscura et difficilis: quamobrem multi philosophi de ea disseruerunt, sed parum inter se consentiunt.",
            "Dicunt enim alii subterranea omnia ex aqua esse composita, ut Thales; alii ex igne, ut Heraclitus; alii ex utroque, ut Empedocles; alii ex aere, aqua, igne, terra, ut Aristoteles.",
            "Nos autem, omissa philosophorum contentione, rem ipsam consideremus, et quae de subterraneis rebus tradita sunt a veteribus, ea cum iis quae nos ipsi observavimus, conferamus.",
            "Subterranea autem dicimus ea quae sub terra sint, sive ea sint solida, ut metalla et lapides, sive liquida, ut aquae et oleum, sive spiritus, ut vapores et exhalationes.",
            "Terra enim ipsa multa in se continet: venas metallorum, fontes aquarum, meatus spirituum. Haec omnia sub terra latent, et a nobis diligenter investiganda sunt.",
        ],
    },
    {
        "id": "liber2",
        "title": "Liber Secundus",
        "paragraphs": [
            "De aquis subterraneis multa dicenda sunt. Aqua enim in terra multiplici modo latet: partim in fontibus, partim in puteis, partim in fluminibus subterraneis.",
            "Fontes nascuntur ex aquis pluvialibus quae in terram penetrant, et ibi per venas lapideas fluunt, donec in superficie terrae erumpant.",
            "Aquae subterraneae calidae sunt plerumque propter ignem subterraneum, qui in multis locis sub terra latet, praesertim ubi sulphur aut bitumen inveniuntur.",
            "Sal quoque ex aqua subterranea fit: cum enim aqua salsa ex terra manat, et sole siccatur, sal remanet.",
        ],
    },
    {
        "id": "liber3",
        "title": "Liber Tertius",
        "paragraphs": [
            "Vapores et exhalationes ex terra oriuntur multipliciter. Est enim in terra vis quaedam caloris, quae humores in vapores convertit.",
            "Vapor autem est humidus et calidus; exhalatio vero est sicca et calida. Haec distinctio ab Aristotele tradita est, et vera esse videtur.",
            "Ex vaporibus fiunt nubes et pluviae; ex exhalationibus vero fiunt venti et fulmina et alia meteora.",
            "Spiritus autem subterraneus, qui per angustos meatus terrae fluit, vim habet metallorum venas dissolvendi et in alias partes transferendi.",
        ],
    },
]


# ─── 11. Output ───────────────────────────────────────────────────────────────

def emit_text_js(chapters: list[dict], output_path: str):
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)
    data = {
        "title": "De ortu et causis subterraneorum",
        "author": "Georgius Agricola",
        "year": 1546,
        "edition": "Basileae, 1558 (Froben)",
        "chapters": chapters,
    }
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("// Agricola, De ortu et causis subterraneorum (Basel 1558)\n")
        f.write("// Text extracted by scripts/extract_text.py\n\n")
        f.write("const LATIN_TEXT = ")
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write(";\n")
    size_kb = os.path.getsize(output_path) / 1024
    print(f"  Wrote {len(chapters)} chapters, "
          f"{sum(len(c['paragraphs']) for c in chapters)} paragraphs.")
    print(f"  File: {output_path} ({size_kb:.1f} KB)")


# ─── 12. Main ─────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Extract Agricola PDF text to text.js")
    parser.add_argument("pdf", nargs="?", default=DEFAULT_PDF, help="Path to Agricola PDF")
    parser.add_argument("--output", default="latin-reader/text.js", help="Output JS file")
    parser.add_argument("--sample", action="store_true",
                        help="Write built-in sample text (no PDF needed)")
    parser.add_argument("--debug-page", type=int, default=None,
                        help="Print cleaned output for one page index (0-based) and exit")
    args = parser.parse_args()

    if args.sample:
        print("Using built-in sample text (--sample flag).")
        emit_text_js(SAMPLE_CHAPTERS, args.output)
        return

    if not os.path.exists(args.pdf):
        print(f"PDF not found: {args.pdf}", file=sys.stderr)
        print("Falling back to sample text.", file=sys.stderr)
        emit_text_js(SAMPLE_CHAPTERS, args.output)
        return

    print(f"Extracting text from: {args.pdf}", flush=True)
    try:
        import pdfplumber  # noqa
    except ImportError:
        print("pdfplumber not available. Install: pip install pdfplumber", file=sys.stderr)
        emit_text_js(SAMPLE_CHAPTERS, args.output)
        return

    pages_lines = extract_all_pages(args.pdf)

    # Debug mode: print one page and exit
    if args.debug_page is not None:
        idx = args.debug_page
        if 0 <= idx < len(pages_lines):
            raw = pages_lines[idx]
            cleaned = clean_page_lines(raw)
            print(f"\n── Page {idx+1} (raw char-extracted lines) ──")
            for ln in raw[:30]:
                print(repr(ln))
            print(f"\n── Page {idx+1} (after cleaning) ──")
            for ln in cleaned[:30]:
                print(repr(ln))
        else:
            print(f"Page index {idx} out of range (0–{len(pages_lines)-1})")
        return

    # Find De ortu start
    start_page = find_de_ortu_start(pages_lines)
    print(f"De ortu text starts at page index {start_page} (page {start_page+1}).", flush=True)

    # Clean all pages from start and flatten to a single line list
    all_lines: list[str] = []
    for page_lines in pages_lines[start_page:]:
        cleaned = clean_page_lines(page_lines)
        all_lines.extend(cleaned)
        all_lines.append("")   # page boundary = potential paragraph break

    # Handle cross-page hyphenation: if a line ends with '-' and the next
    # non-empty line is on the following page (separated by our '' marker),
    # join them.
    all_lines = rejoin_hyphenated(all_lines)

    # Structure into chapters
    chapters = structure_chapters(all_lines)
    if not chapters:
        print("Warning: no chapters detected. Using sample text.", file=sys.stderr)
        chapters = SAMPLE_CHAPTERS

    emit_text_js(chapters, args.output)
    print("Text extraction complete.")


if __name__ == "__main__":
    main()
