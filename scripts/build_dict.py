#!/usr/bin/env python3
"""
build_dict.py — Build offline Lewis & Short dictionary JSON for the Latin Reader.

Downloads plaintext Lewis & Short from GitHub, parses entries, and emits dict.js.

Usage:
    python scripts/build_dict.py [--output latin-reader/dict.js]
"""

import re
import sys
import json
import argparse
import urllib.request
import os

# URL to raw Lewis & Short plaintext data
L_S_URL = "https://raw.githubusercontent.com/josephholsten/plaintext-lewis-short/master/lewis-short.txt"

# Agricola-specific terms to manually ensure/augment
AGRICOLA_TERMS = {
    "vena": {"lemma": "vena", "pos": "n. f.", "gen": "-ae",
             "def": "a vein of ore, mineral vein; blood-vessel, vein; a stream, channel"},
    "fossa": {"lemma": "fossa", "pos": "n. f.", "gen": "-ae",
              "def": "a ditch, trench, channel, pit; an excavation, mine trench"},
    "metallum": {"lemma": "metallum", "pos": "n. n.", "gen": "-i",
                 "def": "a metal; a mine, quarry; metallic ore"},
    "lapis": {"lemma": "lapis", "pos": "n. m.", "gen": "-idis",
              "def": "a stone, rock; a milestone; gemstone; marble"},
    "scoria": {"lemma": "scoria", "pos": "n. f.", "gen": "-ae",
               "def": "dross, slag, scum from smelted ore"},
    "sulphur": {"lemma": "sulphur", "pos": "n. n.", "gen": "-uris",
                "def": "sulphur, brimstone; a sulphurous flame"},
    "bitumen": {"lemma": "bitumen", "pos": "n. n.", "gen": "-inis",
                "def": "bitumen, mineral pitch, asphalt, naphtha"},
    "sal": {"lemma": "sal", "pos": "n. m.", "gen": "salis",
            "def": "salt; brine; sea-water; wit, smartness"},
    "argentum": {"lemma": "argentum", "pos": "n. n.", "gen": "-i",
                 "def": "silver; silver coin, money; silverware"},
    "aurum": {"lemma": "aurum", "pos": "n. n.", "gen": "-i",
              "def": "gold; gold coin; anything made of gold"},
    "cuprum": {"lemma": "cuprum", "pos": "n. n.", "gen": "-i",
               "def": "copper (named from Cyprus); bronze"},
    "stannum": {"lemma": "stannum", "pos": "n. n.", "gen": "-i",
                "def": "an alloy of silver and lead; tin"},
    "plumbum": {"lemma": "plumbum", "pos": "n. n.", "gen": "-i",
                "def": "lead (the metal); lead pipe; a leaden bullet; black lead (graphite)"},
    "ferrum": {"lemma": "ferrum", "pos": "n. n.", "gen": "-i",
               "def": "iron; any iron implement: sword, ploughshare, chisel"},
    "vapor": {"lemma": "vapor", "pos": "n. m.", "gen": "-oris",
              "def": "steam, vapour, exhalation; warmth, heat"},
    "exhalatio": {"lemma": "exhalatio", "pos": "n. f.", "gen": "-onis",
                  "def": "an exhalation, vapour, effluvium rising from the earth"},
    "spiritus": {"lemma": "spiritus", "pos": "n. m.", "gen": "-us",
                 "def": "breath, breathing; air, breeze; spirit, soul; inspiration"},
    "succus": {"lemma": "succus", "pos": "n. m.", "gen": "-i",
               "def": "juice, sap; liquid; a potion; moisture"},
    "liquor": {"lemma": "liquor", "pos": "n. m.", "gen": "-oris",
               "def": "a liquid, fluid; water; a flowing, liquidity"},
    "subterraneus": {"lemma": "subterraneus", "pos": "adj.", "gen": "-a, -um",
                     "def": "underground, subterranean"},
    "terra": {"lemma": "terra", "pos": "n. f.", "gen": "-ae",
              "def": "earth, land, ground, soil; a country, region, territory"},
    "aqua": {"lemma": "aqua", "pos": "n. f.", "gen": "-ae",
             "def": "water; a body of water, stream, sea; rain"},
    "ignis": {"lemma": "ignis", "pos": "n. m.", "gen": "-is",
              "def": "fire, flame; a firebrand; ardour, passion; lightning"},
    "aer": {"lemma": "aer", "pos": "n. m.", "gen": "aeris",
            "def": "air, atmosphere; mist, fog; the lower air"},
}

# Common inflected-form → lemma mappings for high-frequency words
INFLECTION_MAP = {
    # esse
    "est": "sum", "sunt": "sum", "erat": "sum", "erant": "sum",
    "fuit": "sum", "esse": "sum", "sit": "sum", "sint": "sum",
    "erat": "sum", "esset": "sum",
    # common verbs
    "dicit": "dico", "dicunt": "dico", "dixit": "dico",
    "facit": "facio", "faciunt": "facio", "fecit": "facio",
    "habet": "habeo", "habent": "habeo", "habuit": "habeo",
    "potest": "possum", "possunt": "possum", "potuit": "possum",
    "venit": "venio", "veniunt": "venio",
    "dat": "do", "dant": "do", "dedit": "do",
    # pronouns / particles
    "haec": "hic", "hoc": "hic", "huius": "hic", "huic": "hic",
    "hunc": "hic", "hanc": "hic", "his": "hic", "hos": "hic", "has": "hic",
    "eius": "is", "eum": "is", "eam": "is", "eos": "is", "eas": "is",
    "eis": "is", "iis": "is", "ea": "is", "ei": "is",
    "quod": "qui", "quae": "qui", "quem": "qui", "quam": "qui",
    "cuius": "qui", "cui": "qui", "quo": "qui", "qua": "qui",
    "quos": "qui", "quas": "qui", "quibus": "qui",
    "quoque": "quoque",
    # common nouns (a few key forms)
    "terrae": "terra", "terram": "terra", "terrarum": "terra", "terras": "terra",
    "aquae": "aqua", "aquam": "aqua", "aquarum": "aqua", "aquas": "aqua",
    "ignem": "ignis", "igni": "ignis", "ignis": "ignis",
    "aeris": "aer", "aeri": "aer", "aerem": "aer",
    "venae": "vena", "venam": "vena", "venarum": "vena", "venas": "vena",
}


def normalize_key(word: str) -> str:
    """Normalize a Latin word for use as a dictionary key."""
    w = word.lower().strip()
    # j→i, v→u (classical orthography normalization)
    w = w.replace('j', 'i').replace('v', 'u')
    # ligatures
    w = w.replace('æ', 'ae').replace('œ', 'oe')
    # remove diacritics (macrons, etc.)
    w = re.sub(r'[āáàâ]', 'a', w)
    w = re.sub(r'[ēéèê]', 'e', w)
    w = re.sub(r'[īíìî]', 'i', w)
    w = re.sub(r'[ōóòô]', 'o', w)
    w = re.sub(r'[ūúùû]', 'u', w)
    return w


def parse_pos(header: str) -> tuple[str, str]:
    """Extract part-of-speech and genitive from a L&S header line."""
    pos = ""
    gen = ""

    # Try to detect POS from abbreviations
    if re.search(r'\bn\.\s*f\.', header):
        pos = "n. f."
    elif re.search(r'\bn\.\s*m\.', header):
        pos = "n. m."
    elif re.search(r'\bn\.\s*n\.', header):
        pos = "n. n."
    elif re.search(r'\bv\.\s*(tr|intr|dep|a\.|n\.)', header):
        pos = "v."
    elif re.search(r'\badj\.', header):
        pos = "adj."
    elif re.search(r'\badv\.', header):
        pos = "adv."
    elif re.search(r'\bprep\.', header):
        pos = "prep."
    elif re.search(r'\bconj\.', header):
        pos = "conj."
    elif re.search(r'\bpron\.', header):
        pos = "pron."
    elif re.search(r'\bpart\.', header):
        pos = "part."
    elif re.search(r'\binterj\.', header):
        pos = "interj."
    elif re.search(r'\bnum\.', header):
        pos = "num."

    # Try to extract genitive (e.g. "-ae", "- ae", "genit. -ae")
    gen_m = re.search(r'-([a-zæœ]+)', header)
    if gen_m:
        gen = "-" + gen_m.group(1)

    return pos, gen


def truncate_def(text: str, max_chars: int = 200) -> str:
    """Keep only the first definition clause."""
    # Split on semicolons, em-dashes, or numbered entries
    text = text.strip()
    # Remove reference tags like [L., Gr., etc]
    text = re.sub(r'\[[^\]]{0,30}\]', '', text)
    # Cut at double-space or roman numeral marking sub-entries
    text = re.sub(r'\s{2,}[IVX]+\..*', '', text)
    # Collapse whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    # Truncate
    if len(text) > max_chars:
        # Find last sentence boundary before limit
        cut = text.rfind(';', 0, max_chars)
        if cut == -1:
            cut = text.rfind(',', 0, max_chars)
        if cut == -1:
            cut = max_chars
        text = text[:cut].strip()
    return text


def download_ls(url: str) -> list[str]:
    """Download Lewis & Short plaintext, return lines."""
    print(f"Downloading Lewis & Short from {url} ...", flush=True)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "latin-reader-build/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read().decode("utf-8", errors="replace")
        lines = data.splitlines()
        print(f"  Downloaded {len(lines):,} lines.", flush=True)
        return lines
    except Exception as e:
        print(f"  ERROR: {e}", file=sys.stderr)
        return []


def parse_ls_entries(lines: list[str]) -> dict:
    """
    Parse Lewis & Short plaintext into a dict keyed by normalized headword.

    The plaintext format has entries like:
        terra, -ae, f. [...]
        I. Earth, land...

    We look for lines that start a new entry (capitalized headword with comma
    and POS markers) and collect subsequent definition lines.
    """
    entries = {}

    # Regex to detect entry header: word, [forms,] POS abbreviation
    # Examples: "terra, -ae, f." or "aqua, ae, f." or "canis, is, m. and f."
    entry_header_re = re.compile(
        r'^([A-Za-zæœÆŒ\-]+)'      # headword
        r'([,;][^.]{0,60})?'         # optional forms (gen, etc.)
        r'\s*[,;]?\s*'
        r'(n\.|v\.|adj\.|adv\.|prep\.|conj\.|pron\.|part\.|interj\.|num\.|f\.|m\.|[ivxIVX]+\.)'
    )

    current_lemma = None
    current_pos = ""
    current_gen = ""
    current_def_lines = []

    def flush_entry():
        nonlocal current_lemma, current_pos, current_gen, current_def_lines
        if current_lemma:
            raw_def = " ".join(current_def_lines)
            def_text = truncate_def(raw_def)
            key = normalize_key(current_lemma)
            if key and key not in entries:
                entries[key] = {
                    "lemma": current_lemma,
                    "pos": current_pos,
                    "gen": current_gen,
                    "def": def_text,
                }
        current_lemma = None
        current_pos = ""
        current_gen = ""
        current_def_lines = []

    for line in lines:
        line = line.rstrip()
        if not line:
            continue

        m = entry_header_re.match(line)
        if m:
            flush_entry()
            current_lemma = m.group(1)
            header = line
            current_pos, current_gen = parse_pos(header)
            # Definition starts after the header on same line (after last period in header)
            rest = re.sub(r'^[^.]+\.', '', line, count=1).strip()
            if rest:
                current_def_lines = [rest]
        elif current_lemma:
            # continuation line
            current_def_lines.append(line.strip())
            # Stop collecting after first 3 continuation lines to keep defs short
            if len(current_def_lines) > 5:
                current_def_lines = current_def_lines[:5]

    flush_entry()
    return entries


def build_compact_dict(entries: dict) -> dict:
    """
    Merge parsed entries with manually curated Agricola terms and inflection map.
    """
    result = {}

    for key, entry in entries.items():
        result[key] = entry

    # Override/add Agricola-specific terms
    for word, entry in AGRICOLA_TERMS.items():
        key = normalize_key(word)
        result[key] = entry

    # Add inflection map entries (pointing to lemma definitions)
    for form, lemma_word in INFLECTION_MAP.items():
        key = normalize_key(form)
        lemma_key = normalize_key(lemma_word)
        if key not in result:
            if lemma_key in result:
                base = result[lemma_key].copy()
                base["form_of"] = result[lemma_key]["lemma"]
                result[key] = base
            else:
                result[key] = {"lemma": lemma_word, "pos": "", "gen": "", "def": f"(form of {lemma_word})"}

    return result


def emit_js(entries: dict, output_path: str):
    """Write the dictionary as a JS constant."""
    os.makedirs(os.path.dirname(output_path) if os.path.dirname(output_path) else ".", exist_ok=True)

    # Sort for deterministic output
    sorted_entries = dict(sorted(entries.items()))

    print(f"Writing {len(sorted_entries):,} entries to {output_path} ...", flush=True)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write("// Lewis & Short Latin Dictionary — offline bundle for latin-reader\n")
        f.write("// Built by scripts/build_dict.py\n")
        f.write("// Sources: Lewis & Short (public domain), Agricola specialist terms\n\n")
        f.write("const LATIN_DICT = ")
        json.dump(sorted_entries, f, ensure_ascii=False, separators=(',', ':'))
        f.write(";\n")

    size_kb = os.path.getsize(output_path) / 1024
    print(f"  Done. File size: {size_kb:.1f} KB", flush=True)


def main():
    parser = argparse.ArgumentParser(description="Build Lewis & Short dict.js for latin-reader")
    parser.add_argument("--output", default="latin-reader/dict.js", help="Output JS file path")
    parser.add_argument("--local", help="Path to local Lewis & Short plaintext file (skip download)")
    args = parser.parse_args()

    if args.local:
        print(f"Reading local file: {args.local}")
        with open(args.local, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    else:
        lines = download_ls(L_S_URL)
        if not lines:
            print("Download failed. Falling back to Agricola-specific terms only.", file=sys.stderr)

    print("Parsing entries...", flush=True)
    entries = parse_ls_entries(lines) if lines else {}
    print(f"  Parsed {len(entries):,} raw entries.", flush=True)

    print("Merging with curated terms...", flush=True)
    full_dict = build_compact_dict(entries)
    print(f"  Total entries: {len(full_dict):,}", flush=True)

    emit_js(full_dict, args.output)
    print("Dictionary build complete.")


if __name__ == "__main__":
    main()
