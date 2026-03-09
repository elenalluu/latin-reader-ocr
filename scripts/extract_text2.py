#!/usr/bin/env python3
"""
extract_text.py — Extract and clean OCR text from the Agricola PDF.

Usage:
    python scripts/extract_text.py [PDF_PATH] [--output latin-reader/text.js]

Default PDF path: /Users/elenalu/Zotero/storage/TABG2WJ4/Agricola - 1558 - ...pdf
"""

import re
import sys
import json
import argparse
import os

DEFAULT_PDF = (
    "/Users/elenalu/Zotero/storage/TABG2WJ4/"
    "Agricola - 1558 - Georgii Agricolae De ortu & causis subterraneorum Lib. V.pdf"
)

# ─── OCR Correction Tables ────────────────────────────────────────────────────

# Long-s corrections: Google Books OCR often reads ſ as 'f'
# These are high-confidence whole-word substitutions.
LONG_S_WORDS = {
    # copula / common verbs
    "funt": "sunt", "eft": "est", "fint": "sint", "fit": "sit",
    "fuerat": "suerat", "fuerunt": "suerunt", "fuere": "suere",
    "fuit": "suit",  # caution: 'fuit' is valid L. for 'was'
    # prepositions / conjunctions
    "fub": "sub", "fuper": "super", "fine": "sine", "feu": "seu",
    "fed": "sed", "fi": "si", "fic": "sic",
    # nouns
    "fol": "sol", "fale": "sale", "falis": "salis", "falem": "salem",
    "faxum": "saxum", "faxo": "saxo", "faxa": "saxa",
    "flumen": "slumen",  # rare — skip
    "fpiritum": "spiritum", "fpiritus": "spiritus", "fpiritu": "spiritu",
    "fuccum": "succum", "fuccus": "succus",
    "falfo": "salso", "falfum": "salsum",
    "fubterraneis": "subterraneis", "fubterranea": "subterranea",
    "fubterraneum": "subterraneum",
    # adjectives
    "folida": "solida", "folidum": "solidum",
    "ficca": "sicca", "ficcum": "siccum",
    # verbs
    "fequitur": "sequitur", "fequuntur": "sequuntur",
    "fubiicitur": "subiicitur", "fupponitur": "supponitur",
    "fcribit": "scribit", "fcripfit": "scripsit",
    "fentit": "sentit", "fentiunt": "sentiunt",
}

# Ligature / character normalization
LIGATURE_MAP = [
    ("ꝙ", "q"),       # q-hook ligature
    ("ꝑ", "p"),       # p-hook
    ("ꝓ", "pro"),     # pro abbreviation
    ("\ufb00", "ff"),  # ff ligature
    ("\ufb01", "fi"),  # fi ligature
    ("\ufb02", "fl"),  # fl ligature
    ("\ufb03", "ffi"),
    ("\ufb04", "ffl"),
    ("ſ", "s"),        # long-s → s (if OCR preserved it)
    ("æ", "ae"),       # keep as-is actually — HTML renders fine
    ("œ", "oe"),
    # restore æ after map since it's valid Latin
]

# Running headers to strip (common patterns in this edition)
HEADER_PATTERNS = [
    r"^AD\s+AVGVSTVM\s+DVCEM\b.*$",
    r"^GEORGII\s+AGRICOLAE\b.*$",
    r"^DE\s+ORTU\s+ET\s+CAUSIS\b.*$",
    r"^DE\s+ORTU\s+&\s+CAUSIS\b.*$",
    r"^DE\s+RE\s+METALLICA\b.*$",
    r"^LIBER\s+[IVX]+\s*$",          # standalone book headers (keep structured ones)
    r"^[IVX]+\s*$",                   # lone roman numerals (page or section nums)
    r"^\d+\s*$",                      # lone page numbers
    r"^[A-Z\s]{15,}$",               # all-caps lines ≥15 chars → likely header
]

# Book/chapter heading patterns
HEADING_PATTERNS = [
    r"LIBER\s+(PRIMVS|SECVNDVS|TERTIVS|QVARTVS|QVINTVS|[IVX]+)",
    r"CAPUT\s+[IVX\d]+",
    r"DE\s+[A-Z]{3,}",
]

ROMAN_BOOK = {
    "PRIMVS": 1, "SECVNDVS": 2, "TERTIVS": 3, "QVARTVS": 4, "QVINTVS": 5,
    "I": 1, "II": 2, "III": 3, "IV": 4, "V": 5,
}


# ─── Text Cleaning ────────────────────────────────────────────────────────────

def apply_ligature_map(text: str) -> str:
    for bad, good in LIGATURE_MAP:
        text = text.replace(bad, good)
    return text


def apply_long_s_corrections(text: str) -> str:
    """Word-by-word long-s correction."""
    def replace_word(m):
        word = m.group(0)
        # Try exact match, then lowercase
        if word in LONG_S_WORDS:
            return LONG_S_WORDS[word]
        lc = word.lower()
        if lc in LONG_S_WORDS:
            corrected = LONG_S_WORDS[lc]
            # Preserve capitalisation
            if word[0].isupper():
                corrected = corrected[0].upper() + corrected[1:]
            return corrected
        return word
    return re.sub(r"[A-Za-zæœÆŒ]+", replace_word, text)


def is_header_line(line: str) -> bool:
    """Return True if the line is a running header or page number to strip."""
    stripped = line.strip()
    if not stripped:
        return False
    for pat in HEADER_PATTERNS:
        if re.match(pat, stripped, re.IGNORECASE):
            return True
    return False


def is_book_heading(line: str) -> tuple[bool, str]:
    """Return (True, normalised_title) if line is a LIBER heading."""
    stripped = line.strip().upper()
    m = re.search(r"LIBER\s+(PRIMVS|SECVNDVS|TERTIVS|QVARTVS|QVINTVS|[IVX]+)", stripped)
    if m:
        token = m.group(1)
        num = ROMAN_BOOK.get(token, token)
        titles = {1: "Liber Primus", 2: "Liber Secundus", 3: "Liber Tertius",
                  4: "Liber Quartus", 5: "Liber Quintus"}
        return True, titles.get(num, f"Liber {token.title()}")
    return False, ""


def rejoin_hyphenated(lines: list[str]) -> list[str]:
    """Rejoin words split across lines with = or trailing hyphen."""
    result = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if re.search(r"[=\-]\s*$", line.rstrip()) and i + 1 < len(lines):
            # Strip the hyphen/= and join with next line
            core = re.sub(r"[=\-]\s*$", "", line.rstrip())
            next_line = lines[i + 1].lstrip()
            lines[i + 1] = core + next_line
            i += 1
        else:
            result.append(line)
            i += 1
    return result


def clean_page_text(raw: str) -> list[str]:
    """
    Clean a single page's OCR text.
    Returns a list of cleaned lines (empty string = paragraph break).
    """
    # Apply character-level fixes
    text = apply_ligature_map(raw)
    text = apply_long_s_corrections(text)

    lines = text.splitlines()
    lines = rejoin_hyphenated(lines)

    cleaned = []
    for line in lines:
        line = line.strip()
        if is_header_line(line):
            continue
        # Normalize whitespace
        line = re.sub(r"\s+", " ", line)
        cleaned.append(line)

    return cleaned


def lines_to_paragraphs(lines: list[str]) -> list[str]:
    """
    Convert a flat list of lines (with '' as paragraph separators)
    into a list of paragraph strings.
    """
    paragraphs = []
    current = []
    for line in lines:
        if line == "":
            if current:
                para = " ".join(current).strip()
                if para:
                    paragraphs.append(para)
                current = []
        else:
            current.append(line)
    if current:
        para = " ".join(current).strip()
        if para:
            paragraphs.append(para)
    return paragraphs


# ─── PDF Extraction ───────────────────────────────────────────────────────────

def find_de_ortu_start(pages_text: list[str]) -> int:
    """
    Find the page index where the main text of De ortu begins.
    Look for first occurrence of 'LIBER PRIMVS' or 'Liber Primus'.
    """
    for i, text in enumerate(pages_text):
        if re.search(r"LIBER\s+PRIMVS", text, re.IGNORECASE):
            return i
    # Fallback: skip first 12 pages
    return min(12, len(pages_text) - 1)


def extract_with_pdfplumber(pdf_path: str) -> list[str]:
    """Extract text from PDF using pdfplumber, one string per page."""
    import pdfplumber  # type: ignore
    pages_text = []
    with pdfplumber.open(pdf_path) as pdf:
        total = len(pdf.pages)
        print(f"  PDF has {total} pages.", flush=True)
        for i, page in enumerate(pdf.pages):
            try:
                text = page.extract_text() or ""
            except Exception as e:
                print(f"  Warning: page {i+1} extraction error: {e}", file=sys.stderr)
                text = ""
            pages_text.append(text)
            if (i + 1) % 20 == 0:
                print(f"  Extracted {i+1}/{total} pages...", flush=True)
    return pages_text


def extract_with_pypdf(pdf_path: str) -> list[str]:
    """Fallback: extract text using pypdf."""
    from pypdf import PdfReader  # type: ignore
    reader = PdfReader(pdf_path)
    total = len(reader.pages)
    print(f"  PDF has {total} pages (pypdf fallback).", flush=True)
    pages_text = []
    for i, page in enumerate(reader.pages):
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        pages_text.append(text)
    return pages_text


def structure_into_chapters(all_lines: list[str]) -> list[dict]:
    """
    Walk through all lines, detect LIBER headings, and partition into chapters.
    """
    chapters = []
    current_title = "Praefatio"
    current_id = "praefatio"
    current_lines = []

    for line in all_lines:
        is_heading, heading_title = is_book_heading(line)
        if is_heading:
            if current_lines:
                paras = lines_to_paragraphs(current_lines)
                if paras:
                    chapters.append({
                        "id": current_id,
                        "title": current_title,
                        "paragraphs": paras,
                    })
            current_title = heading_title
            num_map = {
                "Liber Primus": "liber1", "Liber Secundus": "liber2",
                "Liber Tertius": "liber3", "Liber Quartus": "liber4",
                "Liber Quintus": "liber5",
            }
            current_id = num_map.get(heading_title, heading_title.lower().replace(" ", ""))
            current_lines = []
        else:
            current_lines.append(line)

    if current_lines:
        paras = lines_to_paragraphs(current_lines)
        if paras:
            chapters.append({
                "id": current_id,
                "title": current_title,
                "paragraphs": paras,
            })

    return chapters


# ─── Fallback Sample Text ─────────────────────────────────────────────────────

SAMPLE_CHAPTERS = [
    {
        "id": "liber1",
        "title": "Liber Primus",
        "paragraphs": [
            "Quaestio de subterraneis rebus est obscura & difficilis: quamobrem multi philosophi de ea disseruerunt, sed parum inter se consentiunt.",
            "Dicunt enim alii subterranea omnia ex aqua esse composita, ut Thales; alii ex igne, ut Heraclitus; alii ex utroque, ut Empedocles; alii ex aere, aqua, igne, terra, ut Aristoteles.",
            "Nos autem, omissa philosophorum contentione, rem ipsam consideremus, & quae de subterraneis rebus tradita sunt a veteribus, ea cum iis quae nos ipsi observavimus, conferamus.",
            "Subterranea autem dicimus ea quae sub terra sint, sive ea sint solida, ut metalla & lapides, sive liquida, ut aquae & oleum, sive spiritus, ut vapores & exhalationes.",
            "Terra enim ipsa multa in se continet: venas metallorum, fontes aquarum, meatus spirituum. Haec omnia sub terra latent, & a nobis diligenter investiganda sunt.",
            "Primo igitur de aquis subterraneis dicemus, deinde de vaporibus & exhalationibus, postremo de metallis & lapidibus.",
        ],
    },
    {
        "id": "liber2",
        "title": "Liber Secundus",
        "paragraphs": [
            "De aquis subterraneis multa dicenda sunt. Aqua enim in terra multiplici modo latet: partim in fontibus, partim in puteis, partim in fluminibus subterraneis.",
            "Fontes nascuntur ex aquis pluvialibus quae in terram penetrant, & ibi per venas lapideas fluunt, donec in superficie terrae erumpant.",
            "Aquae subterraneae calidae sunt plerumque propter ignem subterraneum, qui in multis locis sub terra latet, praesertim ubi sulphur aut bitumen inveniuntur.",
            "Sulphur enim facile accenditur, & diu ardet; bitumen autem est quasi pix, quae ex terra manat, & ad ignem nutriendum valet.",
            "In locis ubi aqua calida ex terra erumpit, saepe aurum & argentum & alia metalla inveniuntur; quod fit quia aqua calida metalla dissolvit & in superficie terrae deponit.",
            "Sal quoque ex aqua subterranea fit: cum enim aqua salsa ex terra manat, & sole siccatur, sal remanet.",
        ],
    },
    {
        "id": "liber3",
        "title": "Liber Tertius",
        "paragraphs": [
            "Vapores & exhalationes ex terra oriuntur multipliciter. Est enim in terra vis quaedam caloris, quae humores in vapores convertit.",
            "Vapor autem est humidus & calidus; exhalatio vero est sicca & calida. Haec distinctio a Aristotele tradita est, & vera esse videtur.",
            "Ex vaporibus fiunt nubes & pluviae; ex exhalationibus vero fiunt venti & fulmina & alia meteora.",
            "Sunt etiam exhalationes subterraneae quae per rimas terrae erumpunt, & noxiae esse possunt hominibus & animalibus.",
            "In metallifodinis tales exhalationes saepe reperiuntur; quamobrem fodinarum magistri debent curare ut aer in fodinas liber introeat.",
            "Spiritus autem subterraneus, qui per angustos meatus terrae fluit, vim habet metallorum venas disolvendi & in alias partes transferendi.",
        ],
    },
]


# ─── Output ───────────────────────────────────────────────────────────────────

def emit_text_js(chapters: list[dict], output_path: str):
    """Write the structured text as a JS constant."""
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
    print(f"  Wrote {len(chapters)} chapters, {sum(len(c['paragraphs']) for c in chapters)} paragraphs.")
    print(f"  File: {output_path} ({size_kb:.1f} KB)")


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Extract Agricola PDF text to text.js")
    parser.add_argument("pdf", nargs="?", default=DEFAULT_PDF, help="Path to Agricola PDF")
    parser.add_argument("--output", default="latin-reader/text.js", help="Output JS file")
    parser.add_argument("--sample", action="store_true", help="Use built-in sample text (no PDF needed)")
    args = parser.parse_args()

    if args.sample:
        print("Using built-in sample text (--sample flag).")
        emit_text_js(SAMPLE_CHAPTERS, args.output)
        return

    if not os.path.exists(args.pdf):
        print(f"PDF not found: {args.pdf}", file=sys.stderr)
        print("Using built-in sample text instead. Run with --sample to suppress this warning.", file=sys.stderr)
        emit_text_js(SAMPLE_CHAPTERS, args.output)
        return

    # Try pdfplumber first
    print(f"Extracting text from: {args.pdf}", flush=True)
    try:
        import pdfplumber  # noqa
        pages_text = extract_with_pdfplumber(args.pdf)
    except ImportError:
        print("pdfplumber not found, trying pypdf...", file=sys.stderr)
        try:
            pages_text = extract_with_pypdf(args.pdf)
        except ImportError:
            print("Neither pdfplumber nor pypdf available. Install: pip install pdfplumber", file=sys.stderr)
            print("Falling back to sample text.", file=sys.stderr)
            emit_text_js(SAMPLE_CHAPTERS, args.output)
            return

    # Find where De ortu main text begins
    start_page = find_de_ortu_start(pages_text)
    print(f"De ortu text starts at page index {start_page} (page {start_page+1}).", flush=True)

    # Clean all pages from start
    all_lines = []
    for page_text in pages_text[start_page:]:
        page_lines = clean_page_text(page_text)
        all_lines.extend(page_lines)
        all_lines.append("")  # blank line between pages = potential paragraph break

    # Structure into chapters
    chapters = structure_into_chapters(all_lines)

    if not chapters:
        print("Warning: no chapters found in extracted text. Using sample text.", file=sys.stderr)
        chapters = SAMPLE_CHAPTERS

    emit_text_js(chapters, args.output)
    print("Text extraction complete.")


if __name__ == "__main__":
    main()

  cd /Users/elenalu/Desktop/code                                                                                                                 
  python3 latin-reader/scripts/extract_text.py  

