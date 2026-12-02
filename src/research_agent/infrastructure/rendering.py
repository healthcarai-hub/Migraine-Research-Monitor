"""Jinja2 rendering of the digital edition (HTML and plain text). The print edition has its own renderer, to be added when its template exists."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from ..domain.newsletter import format_long_date, format_pub
from ..domain.selection import SOURCES
from ..ports import RenderedIssue

TEMPLATES = Path(__file__).resolve().parents[1] / "templates"


def badge_tone(label: str, accent: str) -> tuple[str, str]:
    """Background and text colour for a label pill, chosen by what the label says."""
    low = label.lower()
    if low == "retracted":
        return "#fde8e8", "#b42318"
    if low.startswith("full text"):
        return "#e6f4ea", "#166534"
    if low.startswith("open access"):
        return "#e6eef8", "#1d4e89"
    if low.startswith("preprint"):
        return "#fff4e0", "#92400e"
    if low.startswith("monitored"):
        return "#eef2f8", accent
    return "#f1f5f9", "#475569"


SOURCE_COVERAGE = {"OpenAlex": "Open catalogue of scholarly works", "Crossref": "Publisher and DOI registration records",
                   "Europe PMC": "Life-sciences literature, including PubMed Central and preprints", "PubMed": "Biomedical literature database of the U.S. National Library of Medicine",
                   "ClinicalTrials.gov": "Registry of clinical studies of the U.S. National Library of Medicine"}


def glance(items, cfg, active_sources: list[str]) -> dict:
    """The At a glance panel: where this edition's publications came from. Only sources, journals and researchers with publications are listed, most first.
    A publication found by several sources counts once for each, so the source counts can add up to more than the total."""
    count = lambda seq: sorted(Counter(seq).items(), key=lambda kv: (-kv[1], kv[0]))
    by_source = Counter(name for it in items for name in it.sources if name in active_sources)
    order = {name: i for i, name in enumerate(SOURCES.values())}
    sources = sorted(by_source.items(), key=lambda kv: (-kv[1], order.get(kv[0], 99)))
    journals = {}
    for it in items:
        if it.journal_key:
            journals.setdefault(it.journal_key, [it.journal_name, it.journal_tier, 0])[2] += 1
    journals = sorted(journals.values(), key=lambda j: (-j[2], j[0]))
    present = {j[1] for j in journals}
    tiers = [(t.title(), note) for t, note in cfg.priority_notes.items() if t in present and note]     # in the order the profile lists them (core first), not the order journals happen to appear
    researchers = count(name for it in items for name in dict.fromkeys(it.researchers))
    return {"total": len(items), "full_text": sum("Full text available" in it.badges for it in items), "followed": sum(bool(it.watched) for it in items),
            "sources": [(n, SOURCE_COVERAGE.get(n, ""), c) for n, c in sources], "journals": [(n, t.title(), c) for n, t, c in journals], "tiers": tiers, "researchers": researchers}


def _list_words(names: list[str], last: str = "and") -> str:
    """['A', 'B', 'C'] -> 'A, B and C'."""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" {last} " + names[-1]


def monitored_kinds(profile) -> list[str]:
    """Which of 'journals' and 'researchers' this profile monitors; the newsletter names no other."""
    return [kind for kind, on in (("journals", profile.monitor_journals), ("researchers", profile.monitor_researchers)) if on]


def app_link_text(cfg, kinds: list[str]) -> str:
    if cfg.app_link and cfg.app_link.text:
        return cfg.app_link.text
    filters = _list_words(["source", *[k.rstrip("s") for k in kinds], "topic"], "or")
    return f"Search every paper we have collected, filter by {filters}, and read the full text we hold."


def glance_header(panel: dict, profile, cfg) -> dict:
    """The At a glance panel's headline numbers and its two sentences. A profile without a PDF shows no full-text count; one that monitors
    neither journals nor researchers shows no monitored count."""
    kinds = monitored_kinds(profile)
    tiles = [(panel["total"], "Publications in this edition", f"publication{'' if panel['total'] == 1 else 's'} in this edition")]
    if cfg.print_edition.enabled:
        tiles.append((panel["full_text"], "With full text available", "with full text available"))
    if kinds:
        words = _list_words(kinds, "or")
        tiles.append((panel["followed"], f"From monitored {words}", f"from monitored {words}"))
    n = len(panel["sources"])
    tiles.append((n, "Retrieval sources contributing", f"retrieval source{'' if n == 1 else 's'} contributing"))
    return {"tiles": tiles, "subtitle": f"The {_list_words(['sources', *kinds])} from which the publications in this edition were drawn."}


class JinjaNewsletterRenderer:
    def __init__(self, directory: Path | None = None):
        self.env = Environment(
            loader=FileSystemLoader(directory or TEMPLATES),
            autoescape=lambda name: bool(name and name.endswith(".html.j2")),   # entity-escape the HTML only, never the plain-text alternative
            trim_blocks=True, lstrip_blocks=True)

    def render(self, *, subject, profile, cfg, week_end, window_start, window_end, sections, counts, built_at, ai_summaries=False, model=None, held_back=0, sources=None) -> RenderedIssue:
        day = lambda d: format_pub(d.date().isoformat() if hasattr(d, "date") else d.isoformat())
        items = [it for sec in sections for _, grp in sec.groups for it in grp]
        stats = {"full_text": sum("Full text available" in it.badges for it in items), "followed": sum(bool(it.watched) for it in items)}
        panel = glance(items, cfg, sources or list(SOURCES.values()))
        panel.update(glance_header(panel, profile, cfg))
        if not cfg.print_edition.enabled:
            stats["full_text"] = 0                      # no full-text counts anywhere without a PDF (the preview line reads this)
        ctx = {"app_text": app_link_text(cfg, monitored_kinds(profile)), "glance": panel, "tone": lambda label: badge_tone(label, cfg.accent_color), "stats": stats, "subject": subject, "cfg": cfg, "sections": sections, "total": sum(counts.values()), "week_end_text": format_pub(week_end.isoformat()), "date_long": format_long_date(week_end),
               "window_text": f"{day(window_start)} to {day(window_end)}", "ai_summaries": ai_summaries, "held_back": held_back, "sources_text": _list_words(sources or list(SOURCES.values())), "built_text": built_at.strftime("%-d %b %Y %H:%M UTC")}
        html = self.env.get_template("newsletter.html.j2").render(**ctx)
        text = re.sub(r"\n{3,}", "\n\n", self.env.get_template("newsletter.txt.j2").render(**ctx)).strip() + "\n"
        return RenderedIssue(subject, html, text)
