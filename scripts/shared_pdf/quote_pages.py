"""Map manuscript quotes to printed PDF page numbers.

Given a PDF and one or more needle strings (quote fragments), locate the
page(s) that contain each needle and return the **printed** page number
when possible (PDF page labels, then footer/header digit heuristics),
falling back to 1-based PDF index.

Dependencies: ``pypdf`` (preferred) or ``pdftotext`` on PATH.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

WHITESPACE_RE = re.compile(r"\s+")
SOFT_HYPHEN_RE = re.compile("\u00ad")
DIGIT_LINE_RE = re.compile(r"^\d{1,4}$")
# Common journal header crumbs that are not page numbers.
HEADER_NOISE = {
    "journal",
    "volume",
    "vol",
    "no",
    "pp",
    "doi",
}


@dataclass(frozen=True)
class QuotePageHit:
    needle: str
    found: bool
    pdf_index: Optional[int] = None  # 1-based page index in the file
    printed_page: Optional[str] = None  # label / footer digit as string
    source: Optional[str] = None  # page_label | footer_digit | header_digit | pdf_index
    snippet: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_text(text: str) -> str:
    """Collapse whitespace and soft hyphens for robust substring match."""
    text = SOFT_HYPHEN_RE.sub("", text or "")
    text = text.replace("ﬁ", "fi").replace("ﬂ", "fl").replace("ﬀ", "ff")
    return WHITESPACE_RE.sub(" ", text).strip().lower()


def _page_texts_pypdf(path: Path) -> Tuple[List[str], List[str]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    labels = list(getattr(reader, "page_labels", None) or [])
    texts: List[str] = []
    for page in reader.pages:
        texts.append(page.extract_text() or "")
    # pad / trim labels to page count
    if len(labels) < len(texts):
        labels = labels + [""] * (len(texts) - len(labels))
    elif len(labels) > len(texts):
        labels = labels[: len(texts)]
    return texts, labels


def _page_texts_pdftotext(path: Path) -> Tuple[List[str], List[str]]:
    result = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"pdftotext failed for {path}: {result.stderr.strip() or result.returncode}"
        )
    pages = result.stdout.split("\f")
    # drop trailing empty split
    if pages and not pages[-1].strip():
        pages = pages[:-1]
    return pages, [""] * len(pages)


def extract_pages(path: Path) -> Tuple[List[str], List[str]]:
    """Return (page_texts, page_labels). Labels may be empty strings."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    try:
        return _page_texts_pypdf(path)
    except ImportError:
        return _page_texts_pdftotext(path)


def _digit_candidates(text: str) -> List[str]:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    cands: List[str] = []
    # Prefer edges of the page (headers / footers).
    edge = lines[:4] + lines[-6:]
    for ln in edge:
        if DIGIT_LINE_RE.fullmatch(ln):
            cands.append(ln)
            continue
        # e.g. "Blinder 1 437" or "70     Journal of Economic Perspectives"
        m = re.search(r"(?:^|\s)(\d{2,4})(?:\s|$)", ln)
        if not m:
            continue
        token = m.group(1)
        # skip tiny / year-like if surrounded by known noise words
        low = ln.lower()
        if any(n in low for n in HEADER_NOISE) and len(token) == 4 and token.startswith("19"):
            continue
        if token.isdigit() and 1 <= int(token) <= 9999:
            cands.append(token)
    return cands


def _is_yearish(token: str) -> bool:
    return len(token) == 4 and (token.startswith("19") or token.startswith("20"))


def resolve_printed_page(
    text: str,
    *,
    label: str = "",
    pdf_index: int,
) -> Tuple[str, str]:
    """Pick best printed page string and its source."""
    label = (label or "").strip()
    footer = _digit_candidates(text)
    # Prefer catalog page labels when they diverge from 1..N file indices
    # (typical journal pagination embedded as PDF labels).
    if label and label != str(pdf_index):
        return label, "page_label"
    if label and label == str(pdf_index):
        # Likely 1-based file labels (NBER WPs, scanned reprints). Prefer a
        # footer/header digit that differs from the file index — including
        # single-digit body pages (e.g. printed "2" on PDF page 3).
        alts = [d for d in footer if d != label and not _is_yearish(d)]
        if alts:
            # Prefer longer tokens (437 over 1); break ties by later position
            # (footer over header crumbs).
            best = max(alts, key=lambda d: (len(d), footer.index(d)))
            return best, "footer_digit"
        return label, "page_label"
    for dig in footer:
        if not _is_yearish(dig):
            return dig, "footer_digit"
    return str(pdf_index), "pdf_index"


def find_quote_pages(
    path: Path,
    needles: Sequence[str],
    *,
    max_hits_per_needle: int = 1,
) -> List[QuotePageHit]:
    """Locate each needle in ``path`` and attach printed page numbers."""
    texts, labels = extract_pages(path)
    norm_pages = [normalize_text(t) for t in texts]
    results: List[QuotePageHit] = []

    for needle in needles:
        nflat = normalize_text(needle)
        if not nflat:
            results.append(QuotePageHit(needle=needle, found=False))
            continue
        hits = 0
        for i, (raw, flat) in enumerate(zip(texts, norm_pages)):
            if nflat not in flat:
                continue
            pdf_index = i + 1
            label = labels[i] if i < len(labels) else ""
            printed, source = resolve_printed_page(raw, label=label, pdf_index=pdf_index)
            # Build a short snippet around the match in normalized space.
            pos = flat.find(nflat)
            start = max(0, pos - 40)
            end = min(len(flat), pos + len(nflat) + 40)
            snippet = flat[start:end]
            results.append(
                QuotePageHit(
                    needle=needle,
                    found=True,
                    pdf_index=pdf_index,
                    printed_page=printed,
                    source=source,
                    snippet=snippet,
                )
            )
            hits += 1
            if hits >= max_hits_per_needle:
                break
        if hits == 0:
            results.append(QuotePageHit(needle=needle, found=False))
    return results


def cite_page(author_year: str, hit: QuotePageHit) -> str:
    """Format ``Author Year:page`` when found; else ``Author Year``."""
    author_year = author_year.strip()
    if hit.found and hit.printed_page:
        return f"{author_year}:{hit.printed_page}"
    return author_year


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="quote-pages",
        description="Find printed PDF page numbers for quote needles.",
    )
    p.add_argument("pdf", type=Path, help="Path to PDF")
    p.add_argument(
        "needle",
        nargs="*",
        help="Quote fragment(s). Or pass --needles-file.",
    )
    p.add_argument(
        "--needles-file",
        type=Path,
        help="Text file with one needle per line (# comments ok).",
    )
    p.add_argument(
        "--author-year",
        default="",
        help="If set, also emit Author Year:page lines.",
    )
    p.add_argument(
        "--all-hits",
        action="store_true",
        help="Return every matching page per needle (default: first only).",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Print JSON array of hits.",
    )
    return p


def _load_needles(args: argparse.Namespace) -> List[str]:
    needles: List[str] = list(args.needle or [])
    if args.needles_file:
        for line in Path(args.needles_file).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            needles.append(line)
    if not needles:
        raise SystemExit("Provide at least one needle or --needles-file.")
    return needles


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    needles = _load_needles(args)
    hits = find_quote_pages(
        args.pdf,
        needles,
        max_hits_per_needle=999 if args.all_hits else 1,
    )
    if args.json:
        print(json.dumps([h.to_dict() for h in hits], indent=2, ensure_ascii=False))
        return 0
    for hit in hits:
        if args.author_year:
            print(cite_page(args.author_year, hit), end="")
            if hit.found:
                print(
                    f"  [pdf={hit.pdf_index} source={hit.source}]  {hit.needle[:60]}…"
                    if len(hit.needle) > 60
                    else f"  [pdf={hit.pdf_index} source={hit.source}]  {hit.needle}"
                )
            else:
                print(f"  [NOT FOUND]  {hit.needle}")
        else:
            status = (
                f"printed={hit.printed_page} pdf={hit.pdf_index} source={hit.source}"
                if hit.found
                else "NOT FOUND"
            )
            print(f"{status}\t{hit.needle}")
    return 0 if all(h.found for h in hits) else 1


if __name__ == "__main__":
    raise SystemExit(main())
