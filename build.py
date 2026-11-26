#!/usr/bin/env python3
"""Build the static website into _site/.

Usage:
    python3 build.py            # build once
    python3 build.py --serve    # build, then serve _site/ on http://localhost:8000

Needs only Python 3.10+ (standard library). Sources:
    publications.bib        every publication on the site
    data/profile.json       name, position, bio, links, research directions
    data/directions.json    which paper belongs to which research direction
    templates/*.html        page frames with {{placeholders}}
    static/                 CSS, JS, fonts, images, CV PDF (copied as-is)
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_site"

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
MONTH_NAMES = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Fields that are internal bookkeeping and never published in BibTeX downloads.
PRIVATE_FIELDS = {"annote", "keywords", "pubstate", "tppubtype", "urldate", "date", "day"}


# --------------------------------------------------------------------------
# BibTeX parsing
# --------------------------------------------------------------------------

def parse_bibtex(text: str) -> list[dict]:
    """Parse a .bib file into a list of {'type', 'key', 'fields'} dicts.

    Lines outside entries (comments, '#####' notes, '%ACK' lines) are ignored.
    """
    entries = []
    i, n = 0, len(text)
    while True:
        at = text.find("@", i)
        if at < 0:
            break
        # Skip '@' that sits on a comment line.
        line_start = text.rfind("\n", 0, at) + 1
        if text[line_start:at].lstrip().startswith("%"):
            i = at + 1
            continue
        m = re.match(r"@\s*([A-Za-z]+)\s*([{(])", text[at:])
        if not m:
            i = at + 1
            continue
        etype = m.group(1).lower()
        body_start = at + m.end()
        depth, j = 1, body_start
        while j < n and depth:
            c = text[j]
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
            elif c == "\\":
                j += 1
            j += 1
        body = text[body_start:j - 1]
        i = j
        if etype in ("comment", "preamble", "string"):
            continue
        key, _, rest = body.partition(",")
        entries.append({"type": etype, "key": key.strip(), "fields": _parse_fields(rest)})
    return entries


def _parse_fields(s: str) -> dict:
    fields = {}
    i, n = 0, len(s)
    while i < n:
        m = re.compile(r"\s*,?\s*([A-Za-z][\w\-]*)\s*=\s*").match(s, i)
        if not m:
            break
        name = m.group(1).lower()
        i = m.end()
        if i >= n:
            break
        if s[i] == "{":
            depth, j = 1, i + 1
            while j < n and depth:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                elif s[j] == "\\":
                    j += 1
                j += 1
            value = s[i + 1:j - 1]
            i = j
        elif s[i] == '"':
            j = i + 1
            while j < n and s[j] != '"':
                if s[j] == "\\":
                    j += 1
                j += 1
            value = s[i + 1:j]
            i = j + 1
        else:
            m2 = re.compile(r"[^,\n}]+").match(s, i)
            value = m2.group(0).strip() if m2 else ""
            i = m2.end() if m2 else i + 1
        fields[name] = re.sub(r"\s+", " ", value).strip()
    return fields


# --------------------------------------------------------------------------
# LaTeX to text
# --------------------------------------------------------------------------

ACCENTS = {
    "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328",
}
SYMBOLS = {
    r"\&": "&", r"\%": "%", r"\$": "$", r"\_": "_", r"\#": "#",
    r"\ss": "ß", r"\o": "ø", r"\O": "Ø", r"\aa": "å", r"\AA": "Å",
    r"\ae": "æ", r"\AE": "Æ", r"\l": "ł", r"\L": "Ł", r"\i": "ı",
}


def latex_to_text(s: str) -> str:
    import unicodedata

    def accent(m):
        mark, letter = m.group(1), m.group(2)
        letter = "i" if letter in ("\\i", "i") and mark in "'`^\"" else letter
        return unicodedata.normalize("NFC", letter + ACCENTS[mark])

    s = re.sub(r"\\([" + re.escape("'`^\"~=.") + r"])\s*\{?\s*(\\i|[A-Za-z])\s*\}?", accent, s)
    s = re.sub(r"\\([uvHck])\s*\{\s*(\\i|[A-Za-z])\s*\}", accent, s)
    s = re.sub(r"\\([uvHck])\s+([A-Za-z])", accent, s)
    for k, v in sorted(SYMBOLS.items(), key=lambda kv: -len(kv[0])):
        s = s.replace(k, v)
    s = re.sub(r"\\(emph|textit|textbf|textsc|mathrm|text)\s*\{", "{", s)
    s = s.replace("---", "\u2014").replace("--", "\u2013")
    s = s.replace("~", "\u00a0")
    s = s.replace("{", "").replace("}", "")
    s = re.sub(r"\\[A-Za-z]+\s*", "", s)
    return re.sub(r"\s+", " ", s).strip()


# --------------------------------------------------------------------------
# Publication model
# --------------------------------------------------------------------------

@dataclass
class Pub:
    key: str
    bibtype: str
    fields: dict
    title: str = ""
    authors: list[str] = field(default_factory=list)
    year: int = 0
    month: int = 0
    kind: str = ""          # journal | conference | workshop | chapter | thesis | dataset | patent | software
    venue: str = ""
    status: str = "published"  # published | accepted
    award: str = ""
    doi: str = ""
    url: str = ""
    direction: str = "other"
    details: str = ""


KIND_LABELS = {
    "journal": "Journal article",
    "conference": "Conference paper",
    "workshop": "Workshop paper",
    "chapter": "Book chapter",
    "thesis": "PhD thesis",
    "dataset": "Dataset",
    "patent": "Patent",
    "software": "Software",
}
KIND_ORDER = ["journal", "conference", "workshop", "chapter", "thesis", "patent", "dataset", "software"]


def make_pub(entry: dict, rules: dict, overrides: dict) -> Pub:
    f = entry["fields"]
    note = latex_to_text(f.get("note", ""))
    p = Pub(key=entry["key"], bibtype=entry["type"], fields=f)
    p.title = latex_to_text(f.get("title", ""))
    p.authors = [latex_to_text(a) for a in re.split(r"\s+and\s+", f.get("author", "")) if a.strip()]
    p.year = int(re.sub(r"\D", "", f.get("year", "0")) or 0)
    p.month = MONTHS.get(f.get("month", "").strip().lower()[:3], 0)

    t = entry["type"]
    booktitle = latex_to_text(f.get("booktitle", ""))
    howpub = latex_to_text(f.get("howpublished", ""))
    if t == "article":
        p.kind, p.venue = "journal", latex_to_text(f.get("journal", ""))
    elif t == "inproceedings":
        p.kind = "workshop" if "workshop" in booktitle.lower() else "conference"
        p.venue = booktitle
    elif t in ("incollection", "inbook"):
        p.kind, p.venue = "chapter", booktitle
    elif t == "patent":
        p.kind, p.venue = "patent", note or "Patent"
        note = ""
    elif t in ("phdthesis",) or "phd thesis" in note.lower():
        p.kind = "thesis"
        p.venue = latex_to_text(f.get("publisher", "") or f.get("school", ""))
    elif "dataport" in howpub.lower():
        p.kind, p.venue = "dataset", howpub
    elif "github" in howpub.lower() or "github" in f.get("publisher", "").lower():
        p.kind, p.venue = "software", howpub or "GitHub"
    else:
        p.kind, p.venue = "dataset", howpub or latex_to_text(f.get("publisher", ""))

    doi = f.get("doi", "").strip()
    m = re.search(r"doi:\s*(10\.\S+)", note, re.I)
    if not doi and m:
        doi = m.group(1)
    p.doi = doi
    url = f.get("url", "").strip()
    m = re.search(r"url:\s*(\S+)", note, re.I)
    if not url and m:
        url = m.group(1)
    if url and not url.startswith("http"):
        url = "https://" + url
    p.url = url

    low = note.lower()
    if ("accepted" in low or "to be published" in low) and not doi:
        p.status = "accepted"
    if "award" in low:
        p.award = note.strip()

    bits = []
    if f.get("volume"):
        bits.append(f"vol.\u00a0{f['volume']}")
    if f.get("number"):
        bits.append(f"no.\u00a0{f['number']}")
    if f.get("pages"):
        pages = latex_to_text(f["pages"]).replace("-", "\u2013").replace("\u2013\u2013", "\u2013")
        bits.append(f"pp.\u00a0{pages}" if "\u2013" in pages else pages)
    m = re.search(r"art\. no\.\s*\S+", note, re.I)
    if m:
        bits.append(m.group(0))
    if p.kind == "chapter" and f.get("publisher"):
        bits.append(latex_to_text(f["publisher"]))
    p.details = ", ".join(bits)

    # Research direction
    if p.key in overrides:
        p.direction = overrides[p.key]
    else:
        tl = p.title.lower()
        for direction in ("sbi", "mc"):
            if any(w in tl for w in rules.get(direction, [])):
                p.direction = direction
                break
    return p


def clean_bibtex(entry: dict) -> str:
    """Re-emit an entry as tidy BibTeX without internal fields."""
    f = {k: v for k, v in entry["fields"].items() if k not in PRIVATE_FIELDS and v.strip()}
    width = max((len(k) for k in f), default=0)
    lines = [f"@{entry['type']}{{{entry['key']},"]
    for k, v in f.items():
        lines.append(f"  {k.ljust(width)} = {{{v}}},")
    lines.append("}")
    return "\n".join(lines)



# --------------------------------------------------------------------------
# HTML helpers
# --------------------------------------------------------------------------

def esc(s: str) -> str:
    return html.escape(s, quote=True)


def authors_html(authors: list[str], owner: str) -> str:
    out = []
    for a in authors:
        a_html = esc(a)
        if a == owner:
            a_html = f"<strong>{a_html}</strong>"
        out.append(a_html)
    return ", ".join(out)


ICON_EXT = ('<svg class="i" viewBox="0 0 16 16" aria-hidden="true"><path d="M5 11 11 5M6 5h5v5" fill="none" '
            'stroke="currentColor" stroke-width="1.6"/></svg>')

CHIP_LABELS = {
    "journal": "Journal", "conference": "Conference paper", "workshop": "Workshop paper",
    "chapter": "Book chapter", "thesis": "PhD thesis", "dataset": "Dataset",
    "patent": "Patent", "software": "Software",
}


def chip(kind: str) -> str:
    return f'<span class="chip" data-kind="{kind}"><span class="chip-mark" aria-hidden="true"></span>{CHIP_LABELS[kind]}</span>'


def paper_link(p: Pub) -> str:
    if p.doi:
        return f"https://doi.org/{p.doi}"
    return p.url


def timeline_item(p: Pub, owner: str) -> str:
    """A paper in a research direction (home page)."""
    href = paper_link(p)
    title = (f'<a href="{esc(href)}" rel="noopener">{esc(p.title)}</a>' if href else esc(p.title))
    status = ' <span class="status">Accepted for publication</span>' if p.status == "accepted" else ""
    award = f' <span class="award-chip">{esc(p.award)}</span>' if p.award else ""
    show_chip = chip(p.kind) if p.kind in ("journal", "chapter", "thesis", "patent") else ""
    return (
        f'<li class="tl-item"><p class="tl-title">{title}</p>'
        f'<p class="authors">{authors_html(p.authors, owner)}</p>'
        f'<p class="tl-meta">{esc(p.venue)}, {p.year} {show_chip}{status}{award}</p></li>'
    )


def library_item(p: Pub, owner: str, bib: str) -> str:
    """A paper in the publication library (publications page)."""
    bits = [chip(p.kind)]
    if p.venue:
        bits.append(f'<span class="venue">{esc(p.venue)}</span>')
    if p.details:
        bits.append(f'<span class="details">{esc(p.details)}</span>')
    if p.status == "accepted":
        bits.append('<span class="status">Accepted for publication</span>')
    if p.award:
        bits.append(f'<span class="award-chip">{esc(p.award)}</span>')
    href = paper_link(p)
    if href:
        label = "DOI" if p.doi else ("Patent" if p.kind == "patent" else "Link")
        bits.append(f'<a class="link" href="{esc(href)}" rel="noopener">{label}{ICON_EXT}</a>')
    bits.append(
        f'<details class="bib"><summary>BibTeX</summary><div class="bib-body"><pre>{esc(bib)}</pre>'
        f'<button type="button" class="btn btn-small" data-copy>Copy</button></div></details>'
    )
    search = " ".join([p.title, " ".join(p.authors), p.venue, str(p.year), p.doi]).lower()
    return (
        f'<li class="lib-item" id="{esc(p.key)}" data-dir="{p.direction}" data-kind="{p.kind}" '
        f'data-year="{p.year}" data-award="{"1" if p.award else "0"}" data-q="{esc(search)}">'
        f'<span class="lib-year">{p.year}</span>'
        f'<div class="lib-body"><p class="lib-title">{esc(p.title)}</p>'
        f'<p class="authors">{authors_html(p.authors, owner)}</p>'
        f'<p class="lib-meta">{"".join(bits)}</p></div></li>'
    )


def placeholder(text: str, tag: str = "p") -> str:
    return f'<{tag} class="placeholder">{esc(text)}</{tag}>'


def render(template: str, **values: str) -> str:
    missing = set(re.findall(r"\{\{(\w+)\}\}", template)) - values.keys()
    if missing:
        raise SystemExit(f"Unfilled template placeholders: {sorted(missing)}")
    # Single pass, so values that themselves contain '{{...}}' (BibTeX) are left alone.
    return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)


def wrap_label(text: str, width: int = 14) -> list[str]:
    if "\n" in text:  # an explicit line break in profile.json wins
        return [t.strip() for t in text.split("\n")]
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return lines


# --------------------------------------------------------------------------
# Research map (home page)
# --------------------------------------------------------------------------

def map_stations(line: dict, by_key: dict) -> list[dict]:
    """Resolve a map line's stations: papers come from the .bib, demonstrators from profile.json."""
    out = []
    for s in line["stations"]:
        if s.get("key") in by_key:
            p = by_key[s["key"]]
            kind = {"thesis": "thesis", "patent": "patent"}.get(p.kind, "paper")
            out.append({"id": p.key, "label": s["label"], "year": p.year, "title": p.title, "kind": kind,
                        "award": p.award, "href": f"publications/#{p.key}"})
        elif s.get("type") == "demo" and s.get("year"):
            out.append({"id": s.get("id") or s["label"], "label": s["label"], "year": s["year"],
                        "title": s.get("title", s["label"]), "kind": "demo", "award": s.get("award", ""),
                        "href": s.get("url") or ""})
        else:
            print(f"warning: map station {s.get('key') or s.get('label')!r} not found", file=sys.stderr)
    return out


MARKER_LABELS = {"paper": "Paper", "demo": "Demonstrator", "thesis": "PhD thesis", "patent": "Patent"}


def marker_svg(kind: str, x: float, y: float) -> str:
    if kind == "demo":
        return f'<rect x="{x - 7}" y="{y - 7}" width="14" height="14" class="stop"/>'
    if kind in ("thesis", "patent"):
        return f'<rect x="{x - 6.5}" y="{y - 6.5}" width="13" height="13" transform="rotate(45 {x} {y})" class="stop"/>'
    return f'<circle cx="{x}" cy="{y}" r="7.5" class="stop"/>'


STAR = "l2.4 4.8 5.3 .8 -3.8 3.7 .9 5.3 -4.8 -2.5 -4.8 2.5 .9 -5.3 -3.8 -3.7 5.3 -.8z"


def research_map(profile: dict, by_key: dict) -> tuple[str, str]:
    W, H = 1240, 360
    Y1, Y2 = 250, 96
    X0, X1 = 70, 1150
    lines = profile["map"]["lines"]
    dirs = {d["id"]: d for d in profile["directions"]}
    out = [f'<svg class="map" viewBox="0 0 {W} {H}" role="img" aria-labelledby="map-t">'
           f'<title id="map-t">Research map: each line is a research direction, each station a paper, '
           f'demonstrator, patent or thesis</title>']
    pos = {}

    def station(x, y, st, line_cls, above):
        star = f'<path class="star" d="M{x + 13} {y + 3} {STAR}"/>' if st["award"] else ""
        lbl = wrap_label(st["label"])
        ty = y - 22 - 17 * (len(lbl) - 1) - 18 if above else y + 30
        tspans = "".join(f'<tspan x="{x}" dy="{0 if i == 0 else 17}">{esc(t)}</tspan>' for i, t in enumerate(lbl))
        year_y = ty + 17 * (len(lbl) - 1) + 17
        inner = (f'<title>{esc(st["title"])} ({st["year"]})</title>{marker_svg(st["kind"], x, y)}{star}'
                 f'<text class="lbl" x="{x}" y="{ty}" text-anchor="middle">{tspans}</text>'
                 f'<text class="yr" x="{x}" y="{year_y}" text-anchor="middle">{st["year"]}</text>')
        if st["href"]:
            return f'<a href="{esc(st["href"])}" class="station {line_cls}">{inner}</a>'
        return f'<g class="station {line_cls}">{inner}</g>'

    l1 = lines[0]
    s1 = map_stations(l1, by_key)
    step = (X1 - X0) / max(len(s1) - 1, 1)
    for i, st in enumerate(s1):
        pos[st["id"]] = (X0 + i * step, Y1)
    n1 = dirs[l1["direction"]]["number"]
    track = [f'<path class="track line-{n1}" d="M{X0 - 30} {Y1} H{X1 + 40}"/>']
    stations_svg = []
    l2 = lines[1] if len(lines) > 1 else None
    all_stations = list(s1)
    if l2:
        bx, _ = pos[l2["branch_from"]]
        s2 = map_stations(l2, by_key)
        all_stations += s2
        rise = Y1 - Y2
        start2 = bx + rise + 60
        step2 = (X1 - start2) / max(len(s2) - 1, 1) if len(s2) > 1 else 0
        n2 = dirs[l2["direction"]]["number"]
        track.append(f'<path class="track line-{n2}" d="M{bx} {Y1} L{bx + rise} {Y2} H{X1 + 40}"/>')
        track.append(f'<g class="end line-{n2}"><rect x="{X1 + 40}" y="{Y2 - 14}" width="28" height="28"/>'
                     f'<text x="{X1 + 54}" y="{Y2 + 6}" text-anchor="middle">{n2}</text></g>')
        for i, st in enumerate(s2):
            stations_svg.append(station(start2 + i * step2, Y2, st, f"line-{n2}", above=True))
    track.append(f'<g class="end line-{n1}"><rect x="{X1 + 40}" y="{Y1 - 14}" width="28" height="28"/>'
                 f'<text x="{X1 + 54}" y="{Y1 + 6}" text-anchor="middle">{n1}</text></g>')
    prev_above = False
    for st in s1:
        x, y = pos[st["id"]]
        above = not prev_above
        if l2:
            bx0 = pos[l2["branch_from"]][0]
            # A label above the line would cross line 2's diagonal here, so put it below.
            if bx0 - 45 < x < bx0 + 115:
                above = False
        prev_above = above
        stations_svg.append(station(x, y, st, f"line-{n1}", above=above))
    out += track + stations_svg + ["</svg>"]

    # Key: only the marker types that appear on the map, plus any awards by name.
    kinds = [k for k in ("paper", "demo", "patent", "thesis") if any(s["kind"] == k for s in all_stations)]
    items = [f'<li><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true">{marker_svg(k, 10, 10)}</svg>{MARKER_LABELS[k]}</li>'
             for k in kinds]
    for award in dict.fromkeys(s["award"] for s in all_stations if s["award"]):
        items.append(f'<li><svg viewBox="0 0 20 20" width="18" height="18" aria-hidden="true"><path class="star" d="M10 2 {STAR}" '
                     f'transform="translate(-0.2 0)"/></svg>{esc(award)}</li>')
    key = (f'<div class="map-key"><ul>{"".join(items)}</ul>'
           f'<p>Along each line, stations run by year. Select one to read about it.</p></div>')
    return "".join(out), key


# --------------------------------------------------------------------------
# World map of academic stations (home page)
# --------------------------------------------------------------------------

LABEL_SIDE = {"coventry": "left", "melbourne": "left", "seoul": "left"}


def world_map(profile: dict) -> str:
    world = json.loads((ROOT / "data/world.json").read_text(encoding="utf-8"))
    W, H, top, bottom = world["width"], world["height"], world["top"], world["bottom"]
    places = profile.get("places", {})

    def xy(lat, lon):
        return (lon + 180) / 360 * W, (top - lat) / (top - bottom) * H

    visited = {p["iso"] for p in places.values()}
    shapes = "".join(
        f'<path class="{"land visited" if iso in visited else "land"}" d="{d}"/>'
        for iso, d in world["countries"].items())
    home = next((k for k, p in places.items() if p.get("home")), None)
    arcs, marks = [], []
    if home:
        hx, hy = xy(places[home]["lat"], places[home]["lon"])
        for k, p in places.items():
            if k == home:
                continue
            x, y = xy(p["lat"], p["lon"])
            dist = ((x - hx) ** 2 + (y - hy) ** 2) ** 0.5
            cx, cy = (hx + x) / 2, min(hy, y) - max(18, dist * 0.28)
            arcs.append(f'<path class="arc" d="M{hx:.1f} {hy:.1f} Q{cx:.1f} {cy:.1f} {x:.1f} {y:.1f}"/>')
    for k, p in places.items():
        x, y = xy(p["lat"], p["lon"])
        side = LABEL_SIDE.get(k, "right")
        tx = x - 12 if side == "left" else x + 12
        anchor = "end" if side == "left" else "start"
        r = 7 if p.get("home") else 5.5
        marks.append(
            f'<g class="place{" home" if p.get("home") else ""}"><circle cx="{x:.1f}" cy="{y:.1f}" r="{r}"/>'
            f'<text x="{tx:.1f}" y="{y - 2:.1f}" text-anchor="{anchor}" class="city">{esc(p["city"])}</text>'
            f'<text x="{tx:.1f}" y="{y + 14:.1f}" text-anchor="{anchor}" class="when">{esc(p["country"])} · {esc(p["when"])}</text></g>')
    desc = "; ".join(f'{p["city"]}, {p["country"]} ({p["when"]})' for p in places.values())
    return (f'<svg class="world" viewBox="0 0 {W} {H}" role="img" aria-labelledby="world-t world-d">'
            f'<title id="world-t">Map of academic stations</title><desc id="world-d">{esc(desc)}</desc>'
            f'<g class="countries">{shapes}</g>{"".join(arcs)}{"".join(marks)}</svg>')


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def build() -> None:
    profile = json.loads((ROOT / "data/profile.json").read_text(encoding="utf-8"))
    dir_cfg = json.loads((ROOT / "data/directions.json").read_text(encoding="utf-8"))
    entries = parse_bibtex((ROOT / "publications.bib").read_text(encoding="utf-8"))

    seen, pubs, bibs = set(), [], {}
    for e in entries:
        if e["key"] in seen:
            print(f"warning: duplicate BibTeX key {e['key']!r} skipped", file=sys.stderr)
            continue
        seen.add(e["key"])
        p = make_pub(e, dir_cfg.get("rules", {}), dir_cfg.get("overrides", {}))
        pubs.append(p)
        bibs[p.key] = clean_bibtex(e)
    pubs.sort(key=lambda p: (p.year, p.status == "accepted", p.month, p.title), reverse=True)
    by_key = {p.key: p for p in pubs}

    owner = profile["owner_bib_name"]
    directions = profile["directions"]
    years = sorted({p.year for p in pubs})
    today = date.today()
    updated = f"{today.day} {['', 'January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'][today.month]} {today.year}"

    tpl = {name: (ROOT / "templates" / f"{name}.html").read_text(encoding="utf-8")
           for name in ("base", "index", "publications")}

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(ROOT / "static", OUT / "static")
    (OUT / ".nojekyll").write_text("")
    shutil.copy(ROOT / "static" / "favicon.ico", OUT / "favicon.ico")  # browsers ask for /favicon.ico
    # Publish a cleaned BibTeX file, never the raw one (it carries internal notes).
    (OUT / "publications.bib").write_text("\n\n".join(bibs[p.key] for p in pubs) + "\n", encoding="utf-8")

    def count(*kinds):
        return sum(p.kind in kinds for p in pubs)

    stats = [
        (count("journal"), "Journal articles", "journal"),
        (count("conference", "workshop"), "Conference papers", "conference"),
        (count("chapter"), "Book chapters", "chapter"),
        (count("dataset"), "Open datasets", "dataset"),
        (count("patent"), "Granted German patent" if count("patent") == 1 else "Granted German patents", "patent"),
    ]
    stats_html = "".join(
        f'<li><a href="publications/?kind={k}"><span class="stat-n">{n}</span><span class="stat-l">{esc(l)}</span></a></li>'
        for n, l, k in stats if n)

    cv = profile.get("cv_pdf")
    cv_button = f'<a class="btn" href="{esc(cv)}">CV (PDF)</a>' if cv else ""

    # ---------- Home ----------
    portrait = (f'<img class="portrait" src="{esc(profile["portrait"])}" alt="Portrait of {esc(profile["name"])}" width="200" height="200">'
                if profile.get("portrait")
                else '<div class="portrait portrait-missing" role="img" aria-label="Portrait to add"><span>Portrait</span></div>')
    statement = (esc(profile["statement"]) if profile.get("statement")
                 else '<span class="placeholder">Placeholder: one or two sentences on what you want to understand ("statement" in data/profile.json).</span>')
    bio = ("".join(f"<p>{esc(x)}</p>" for x in profile["bio"].split("\n\n")) if profile.get("bio")
           else placeholder("Placeholder: a few paragraphs about you and your research in your own words (\"bio\" in data/profile.json)."))
    thesis = next((p for p in pubs if p.kind == "thesis"), None)
    roles = profile.get("roles") or []
    roles_html = "".join(
        f'<li><strong>{esc(r["title"])}</strong>{(", " + esc(r["where"])) if r.get("where") else ""}'
        f'{("<br><span>" + esc(r["detail"]) + "</span>") if r.get("detail") else ""}</li>' for r in roles)
    if not roles_html:
        roles_html = (f'<li><strong>{esc(profile["position"])}</strong><br><span>{esc(profile["affiliation"])}</span></li>')
    def cv_rows(rows: list) -> str:
        return "".join(
            f'<li><span class="cv-when">{esc(r.get("when", ""))}</span><div><p class="cv-title">{esc(r["title"])}</p>'
            + (f'<p>{esc(r["where"])}</p>' if r.get("where") else "")
            + (f'<p class="muted">{esc(r["detail"])}</p>' if r.get("detail") else "")
            + "</div></li>" for r in rows)

    academic_html = cv_rows(profile.get("academic_career", []))
    industry_html = cv_rows(profile.get("industry_career", []))
    edu_rows = list(profile.get("education", []))
    if thesis and edu_rows:
        edu_rows[0] = dict(edu_rows[0], detail=(edu_rows[0].get("detail", "") + f". Thesis: {thesis.title}").lstrip(". "))
    education_html = cv_rows(edu_rows)
    if thesis and thesis.url:
        education_html += f'<li><span class="cv-when"></span><div><p><a href="{esc(thesis.url)}" rel="noopener">Read the thesis{ICON_EXT}</a></p></div></li>'
    projects_html = "".join(
        f'<article class="project"><p class="chips"><span class="tag">{esc(pr["funder"])}</span>'
        + (f'<span class="tag">{esc(pr["role"])}</span>' if pr.get("role") else "") + "</p>"
        + f'<h3>{esc(pr["title"])}</h3>'
        + (f'<p class="proj-meta">{esc(", ".join(x for x in (pr.get("where"), pr.get("period")) if x))}</p>'
           if pr.get("where") or pr.get("period") else "")
        + (f'<p>{esc(pr["summary"])}</p>' if pr.get("summary") else "") + "</article>"
        for pr in profile.get("projects", []))
    teach = profile.get("teaching", {})
    courses_html = "".join(
        (f'<li><span class="cv-when">{esc(c["when"])}</span><div>' if c.get("when") else '<li class="no-when"><div>')
        + f'<p><strong>{esc(c["title"])}</strong>'
        + (f' ({esc(c["level"])})' if c.get("level") else "")
        + (f', {esc(c["where"])}' if c.get("where") else "") + "</p>"
        + (f'<p class="muted">{esc(c["detail"])}</p>' if c.get("detail") else "") + "</div></li>"
        for c in teach.get("courses", []))
    supervision_html = "".join(
        f'<li><p class="sup-title">{esc(t["title"])}</p>'
        + (f'<p class="muted">{esc(t["detail"])}</p>' if t.get("detail") else "") + "</li>"
        for t in teach.get("supervision", []))

    research_blocks = []
    for d in directions:
        sel = [by_key[k] for k in d.get("selected", []) if k in by_key]
        for k in d.get("selected", []):
            if k not in by_key:
                print(f"warning: selected paper {k!r} not found in publications.bib", file=sys.stderr)
        sel.sort(key=lambda p: (p.kind != "journal", -p.year))
        n_dir = sum(p.direction == d["id"] for p in pubs)
        research_blocks.append(
            f'<article class="direction line-{d["number"]}" id="{d["id"]}">'
            f'<div class="dir-text"><p class="dir-badge"><span class="badge">{d["number"]}</span>Direction {d["number"]}</p>'
            f'<h3>{esc(d["title"])}</h3><p>{esc(d["summary"])}</p>'
            f'<p><a href="publications/?dir={d["id"]}">All {n_dir} entries on {esc(d["title"].lower())}</a></p></div>'
            f'<ol class="timeline">{"".join(timeline_item(p, owner) for p in sel)}</ol>'
            f"</article>"
        )
    legend = "".join(
        f'<li class="line-{d["number"]}"><a href="#{d["id"]}"><span class="badge">{d["number"]}</span>{esc(d["title"])}</a></li>'
        for d in directions)

    recog = []
    for p in pubs:
        if p.award:
            recog.append(f'<li><p class="r-title"><span class="award-chip">{esc(p.award)}</span></p>'
                         f'<p><a href="{esc(paper_link(p))}" rel="noopener">{esc(p.title)}</a></p>'
                         f'<p class="muted">{esc(p.venue)}, {p.year}</p></li>')
    for r in profile.get("extra_recognition", []):
        recog.append(f'<li><p class="r-title">{esc(r["title"])}</p><p>{esc(r["detail"])}</p></li>')

    email = profile.get("email")
    if email:
        contact_email = (f'<p class="field-label">E-mail</p><p class="email"><a href="mailto:{esc(email)}">{esc(email)}</a> '
                         f'<button type="button" class="btn btn-small" data-copy-text="{esc(email)}">Copy</button></p>')
    else:
        contact_email = '<p class="field-label">E-mail</p>' + placeholder('Placeholder: your e-mail address ("email" in data/profile.json).')
    address = (f'<p class="field-label">Address</p><address>{"<br>".join(esc(x) for x in profile["address"].splitlines())}</address>'
               if profile.get("address") else "")
    def short_url(u: str) -> str:
        return re.sub(r"^https?://(www\.)?", "", u).rstrip("/")

    links_html = "".join(
        f'<li><span>{esc(l["label"])}</span><a href="{esc(l["url"])}" rel="noopener me">{esc(l.get("display") or short_url(l["url"]))}</a></li>'
        for l in profile.get("links", []) if l.get("url"))

    demo_blocks = []
    for dm in profile.get("demonstrators", []):
        dirn = next(x for x in directions if x["id"] == dm["direction"])
        scheme = (ROOT / "templates" / f'{dm["scheme"]}.html').read_text(encoding="utf-8")
        rel = [by_key[k] for k in dm.get("related", []) if k in by_key]
        rel_html = "".join(
            f'<li><a href="publications/#{p.key}">{esc(p.title)}</a><span class="muted">{esc(p.venue)}, {p.year}</span></li>'
            for p in rel)
        demo_blocks.append(
            f'<article class="demo line-{dirn["number"]}" id="demo-{dm["id"]}">'
            f'<div class="demo-text"><p class="dir-badge"><span class="badge">{dirn["number"]}</span>{esc(dirn["title"])}</p>'
            f'<h3>{esc(dm["title"])}</h3>'
            + (f'<p class="demo-year">{dm["year"]}</p>' if dm.get("year") else "")
            + f'<p>{esc(dm["summary"])}</p></div>'
            + (f'<div class="demo-related"><p class="field-label">Related papers</p><ul class="demo-rel">{rel_html}</ul></div>' if rel_html else "<div></div>")
            + f'<figure class="demo-fig"><div class="demo-scroll">{scheme}</div></figure></article>')

    map_svg, map_key = research_map(profile, by_key)
    index_body = render(
        tpl["index"],
        name=esc(profile["name"]), position=esc(profile["position"]), affiliation=esc(profile["affiliation"]),
        affiliation_links=", ".join(f'<a href="{esc(a["url"])}" rel="noopener">{esc(a["label"])}</a>'
                                    for a in profile.get("affiliation_links", [])),
        intro_roles="".join(f'<p class="role"><strong>{esc(r["title"])}</strong> {esc(r["rest"])}</p>'
                            for r in profile.get("intro_roles", [])),
        portrait=portrait, statement=statement, cv_button=cv_button,
        map=map_svg, map_key=map_key, demos="".join(demo_blocks), legend=legend, stats=stats_html,
        bio=bio, roles=roles_html, research="".join(research_blocks),
        n_dirs=["No", "One", "Two", "Three", "Four"][len(directions)] if len(directions) < 5 else str(len(directions)),
        recognition="".join(recog), academic=academic_html, industry=industry_html, courses=courses_html, supervision=supervision_html, projects=projects_html, world_map=world_map(profile), education=education_html,
        cv_button_small=cv_button, contact_email=contact_email, address=address, links=links_html,
    )
    write_page("index.html", tpl["base"], profile, index_body,
               title=profile["name"],
               description=f"{profile['name']}, {profile['position']} at {profile['affiliation']}. Research on "
                           f"{' and '.join(d['title'].lower() for d in directions)}.",
               page="home", prefix="", updated=updated)

    # ---------- Publications ----------
    kinds_present = [k for k in KIND_ORDER if any(p.kind == k for p in pubs)]
    kind_opts = "".join(f'<option value="{k}">{KIND_LABELS[k]}</option>' for k in kinds_present)
    dir_opts = "".join(f'<option value="{d["id"]}">{esc(d["title"])}</option>' for d in directions)
    if any(p.direction == "other" for p in pubs):
        dir_opts += '<option value="other">Other work</option>'
    coauthors = {a for p in pubs for a in p.authors if a != owner}
    overview = [
        (len(pubs), "Entries", f"{years[0]} to {years[-1]}"),
        (count("journal"), "Journal articles", "Peer-reviewed journals"),
        (count("conference", "workshop"), "Conference papers", "Proceedings and workshops"),
        (len(coauthors), "Coauthors", "People I have published with"),
    ]
    overview_html = "".join(f'<li><span class="stat-n">{n}</span><span class="stat-l">{esc(l)}</span>'
                            f'<span class="stat-s">{esc(s)}</span></li>' for n, l, s in overview)
    pubs_body = render(
        tpl["publications"],
        n_pubs=str(len(pubs)), first_year=str(years[0]), last_year=str(years[-1]),
        overview=overview_html, kind_options=kind_opts, dir_options=dir_opts,
        year_options="".join(f'<option value="{y}">{y}</option>' for y in sorted(years, reverse=True)),
        items="".join(library_item(p, owner, bibs[p.key]) for p in pubs),
        cv_button=cv_button.replace('href="', 'href="../'),
    )
    write_page("publications/index.html", tpl["base"], profile, pubs_body,
               title=f"Publications · {profile['name']}",
               description=f"All {len(pubs)} publications by {profile['name']}, {years[0]} to {years[-1]}, with DOIs and BibTeX.",
               page="pubs", prefix="../", updated=updated)

    # ---------- Legal notice and privacy ----------
    tpl_legal = (ROOT / "templates" / "legal.html").read_text(encoding="utf-8")
    addr_lines = (profile.get("address") or "").splitlines()
    if addr_lines and "germany" not in addr_lines[-1].lower():
        addr_lines[-1] += ", Germany"
    legal_email = (f'<p class="email"><a href="mailto:{esc(email)}">{esc(email)}</a> '
                   f'<button type="button" class="btn btn-small" data-copy-text="{esc(email)}">Copy</button></p>'
                   if email else placeholder('Placeholder: e-mail ("email" in data/profile.json).'))
    legal_body = render(tpl_legal, name=esc(profile["name"]),
                        address="<br>".join(esc(x) for x in addr_lines), email=legal_email)
    write_page("legal/index.html", tpl["base"], profile, legal_body,
               title=f"Legal notice and privacy · {profile['name']}",
               description=f"Legal notice and privacy information for the website of {profile['name']}.",
               page="legal", prefix="../", updated=updated)

    print(f"Built {OUT.relative_to(ROOT)}/ with {len(pubs)} publications.")


def write_page(path: str, base: str, profile: dict, body: str, *, title: str, description: str,
               page: str, prefix: str, updated: str) -> None:
    cv = profile.get("cv_pdf")
    cv_nav = f'<a href="{prefix}{esc(cv)}">CV <small>PDF</small></a>' if cv else ""
    if page == "home":
        subnav = ('<a href="#roadmap">Roadmap</a><a href="#about">About</a><a href="#research">Research</a><a href="#career">Career</a><a href="#funding">Funding</a>'
                  '<a href="#teaching">Teaching</a><a href="#recognition">Recognition</a><a href="#demonstrators">Demonstrators</a><a href="#contact">Contact</a>')
    elif page == "pubs":
        subnav = '<a href="#overview">Overview</a><a href="#library">Publication library</a>'
    else:
        subnav = ""
    import hashlib
    ver = hashlib.sha1((ROOT / "static/css/site.css").read_bytes() + (ROOT / "static/js/site.js").read_bytes()).hexdigest()[:8]
    page_html = render(
        base, ver=ver,
        title=esc(title), description=esc(description), prefix=prefix,
        body=body.replace('href="publications/', f'href="{prefix}publications/'),
        name=esc(profile["name"]), updated=updated, cv_nav=cv_nav,
        subnav=(f'<nav class="sub-nav" aria-label="On this page"><div class="bar">{subnav}</div></nav>' if subnav else ""),
        year=str(date.today().year),
        home_current=' aria-current="page"' if page == "home" else "",
        pubs_current=' aria-current="page"' if page == "pubs" else "",
    )
    target = OUT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(page_html, encoding="utf-8")


def serve(port: int = 8000) -> None:
    import functools
    import http.server

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(OUT))
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"Serving on http://localhost:{port}  (Ctrl+C to stop)")
        httpd.serve_forever()


if __name__ == "__main__":
    build()
    if "--serve" in sys.argv:
        serve()
