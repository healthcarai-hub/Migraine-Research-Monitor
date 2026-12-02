"""Typed field and profile configuration, loaded from YAML. This is where everything field-specific lives."""
from __future__ import annotations

import re
import string
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .content_type import ALL_TYPES, DEFAULT_DIGEST_EXCLUDED
from .newsletter import DEFAULT_WEIGHTS, SECTION_KEYS
from .selection import SOURCES

Track = Literal["A", "B", "AB"]


class GateTerm(BaseModel):
    text: str
    match: Literal["prefix", "exact"] = "exact"
    plain: str | None = None  # word handed to stemming engines (OpenAlex, Crossref, ClinicalTrials.gov)

    @property
    def search_word(self) -> str:
        return self.plain or self.text


class Gate(BaseModel):
    terms: list[GateTerm] = Field(min_length=1)


class BridgeTerms(BaseModel):
    approved: bool = False  # nothing is admitted through the bridge until the client approves the list
    terms: list[str] = Field(default_factory=list)


class Subject(BaseModel):
    code: str
    name: str
    track: Track
    terms: list[str] = Field(min_length=1)
    generic_terms: list[str] = Field(default_factory=list)  # matches that say nothing about the track (the gate word itself)
    ignore_phrases: dict[str, list[str]] = Field(default_factory=dict)  # per term: phrases where the word means something else ("oxidative stress" for "stress")

    @model_validator(mode="after")
    def _ignored_for_known_terms(self) -> "Subject":
        unknown = sorted(set(self.ignore_phrases) - set(self.terms))
        if unknown:
            raise ValueError("subject %s: ignore_phrases names %s, which is not one of its terms" % (self.code, unknown))
        return self


class FieldConfig(BaseModel):
    id: str
    name: str
    language: str = "en"
    gate: Gate
    tracks: dict[str, str] = Field(default_factory=dict)
    bridge: BridgeTerms = BridgeTerms()
    subjects: list[Subject] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_subject_codes(self) -> "FieldConfig":
        codes = [s.code for s in self.subjects]
        if len(codes) != len(set(codes)):
            raise ValueError("duplicate subject code in field %s" % self.id)
        return self


class JournalEntry(BaseModel):
    key: str
    name: str
    track: Track
    tier: Literal["core", "targeted"] = "targeted"
    issns: list[str] = Field(min_length=1)  # every ISSN: Crossref indexes print and online separately
    aliases: list[str] = Field(default_factory=list)


class ResearcherEntry(BaseModel):
    key: str
    name: str
    track: Track
    pubmed_names: list[str] = Field(default_factory=list)  # "Surname Initials" forms
    pubmed_name_ambiguous: bool = False  # name search can hit other people; hits are labelled lower confidence
    openalex_ids: list[str] = Field(default_factory=list)
    orcid: str | None = None
    aliases: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _has_a_handle(self) -> "ResearcherEntry":
        self.pubmed_names = list(dict.fromkeys(self.pubmed_names))
        self.openalex_ids = list(dict.fromkeys(self.openalex_ids))
        if not (self.pubmed_names or self.openalex_ids):
            raise ValueError("researcher %s has no PubMed name or OpenAlex ID" % self.key)
        return self


class DigestConfig(BaseModel):
    """What reaches digests and the app by default. Excluded items stay in the database."""
    exclude_content_types: list[str] = Field(default_factory=lambda: list(DEFAULT_DIGEST_EXCLUDED))

    @field_validator("exclude_content_types")
    @classmethod
    def _known(cls, v):
        bad = set(v) - set(ALL_TYPES)
        if bad:
            raise ValueError("unknown content types %s" % sorted(bad))
        return v


class FullTextConfig(BaseModel):
    """Full-text rules for one profile."""
    print_text_regardless_of_licence: bool = True   # owner decision 2026-10-31 for Curt: licences do not limit printing. false = use the two settings below
    print_licences: list[str] = Field(default_factory=lambda: ["cc-by", "cc0"])   # only when the switch above is false
    allow_entitled_in_print: bool = False                                          # only when the switch above is false
    retry_days: int = 7  # ask a provider again about a paper it could not supply after this many days
    recheck_days: int = 90  # keep re-checking for a PMC ID / free copy this long after a paper first entered the index (PMC lags and embargoes lift)


class CapsConfig(BaseModel):
    """How much one edition may carry. Items held back are not marked as sent: they may come back once, in the next edition, ranked lower (`newsletter.carryover_penalty`)."""
    per_section: dict[str, int | None] = Field(default_factory=lambda: {"direct": 30, "mechanisms": 15, "preprints": 10, "trials": 10})  # missing or null = no cap
    total: int | None = None            # optional cap across all sections except retractions
    priority_to_watched: bool = True    # papers from a watched journal or researcher are chosen first when a cap bites (owner decision 2026-10-31)
    max_html_kb: int | None = 95        # safety net: trim the lowest-ranked items until the HTML is under this size; Gmail clips near 100 KB. null = off

    @field_validator("per_section")
    @classmethod
    def _known_sections(cls, v):
        bad = set(v) - set(SECTION_KEYS)
        if bad:
            raise ValueError("unknown newsletter sections %s (use %s)" % (sorted(bad), list(SECTION_KEYS)))
        if any(x is not None and x < 1 for x in v.values()):
            raise ValueError("a cap must be 1 or more; use null for no cap")
        return v

    @field_validator("total", "max_html_kb")
    @classmethod
    def _positive(cls, v):
        if v is not None and v < 1:
            raise ValueError("must be 1 or more; use null to switch it off")
        return v


class FreshnessConfig(BaseModel):
    """Leave out papers that were published long before we found them (late-indexed or picked up by a lookback). They stay in the database and the app."""
    max_publication_age_days: int | None = 7   # days from publication to the day we first stored the paper; null = no limit

    @field_validator("max_publication_age_days")
    @classmethod
    def _non_negative(cls, v):
        if v is not None and v < 0:
            raise ValueError("must be 0 or more; use null for no limit")
        return v


class RankingConfig(BaseModel):
    """Points that decide which papers fill a capped section. Raise a weight to favour that signal; 0 switches it off."""
    weights: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_WEIGHTS))

    @field_validator("weights")
    @classmethod
    def _known(cls, v):
        bad = set(v) - set(DEFAULT_WEIGHTS)
        if bad:
            raise ValueError("unknown ranking signals %s (use %s)" % (sorted(bad), list(DEFAULT_WEIGHTS)))
        if any(x < 0 for x in v.values()):
            raise ValueError("a weight must be 0 or more")
        return {**DEFAULT_WEIGHTS, **v}


class SignatureConfig(BaseModel):
    """Who the edition is from, shown under the closing line. Everything except the name is optional."""
    name: str
    title: str | None = None
    email: str | None = None
    phone: str | None = None
    disclaimer: str | None = None


class AppLinkConfig(BaseModel):
    """A box under the At a glance panel that sends the reader to the web application. Leave `app_link` out of the profile for no box."""
    url: str
    title: str = "Explore this edition and the full database"
    text: str | None = None      # None = a sentence that names only what the profile monitors (see rendering.app_link_text)
    button: str = "Open the web app"
    note: str = "Sign in with the access token we gave you."      # empty for no note; never put a token itself in the email

    @model_validator(mode="after")
    def _https(self) -> "AppLinkConfig":
        if not self.url.startswith("https://"):
            raise ValueError("app_link.url must start with https://")
        return self


class PrintBands(BaseModel):
    """Priority bands for the printed edition, from the ranking score. A loose guide until the client gives strict criteria; the score is never printed."""
    high_min: int = 8      # this score or more: High, a full card on a page of its own
    medium_min: int = 5    # this score up to High: Medium, a compact card; below it: Listed, a row

    @model_validator(mode="after")
    def _ordered(self) -> "PrintBands":
        if not 0 <= self.medium_min < self.high_min:
            raise ValueError("print_edition.bands: need 0 <= medium_min < high_min")
        return self


class PrintConfig(BaseModel):
    """The printed (PDF) edition: the same papers as the weekly edition, laid out for paper. Set `enabled: false` for no PDF."""
    enabled: bool = True
    title: str | None = None            # the cover title; the newsletter title when left out
    recipient: str | None = None        # who it is for, as named in the reading guide ("what Curt monitors"); the profile name when left out
    label: str = "Weekly research edition"   # the small capitals line above the title
    running_header: str | None = None   # small text at the top of every page; the title when left out
    credit: str | None = None           # the line printed on the last page only; newsletter.footer when left out
    bands: PrintBands = PrintBands()
    max_chips: int = 6                  # chips under a title; more are shortened to '+N more'

    @field_validator("max_chips")
    @classmethod
    def _chips(cls, v):
        if v < 3:
            raise ValueError("max_chips must be at least 3")
        return v


def _compiles(patterns: list[str]) -> list[str]:
    for p in patterns:
        try:
            re.compile(p)
        except re.error as exc:
            raise ValueError(f"not a valid pattern: {p!r} ({exc})") from None
    return patterns


class OffTopicRule(BaseModel):
    """A paper is off topic when every pattern (a case-insensitive regular expression) is found in the title, or in the title and abstract."""
    model_config = ConfigDict(extra="forbid")
    patterns: list[str] = Field(min_length=1)
    where: Literal["title", "text"] = "text"

    @field_validator("patterns")
    @classmethod
    def _valid(cls, v):
        return _compiles(v)


class RelevanceConfig(BaseModel):
    """Which collected papers the newsletter carries. Newsletter only: every paper stays stored and searchable. Left out of a profile = all of them."""
    model_config = ConfigDict(extra="forbid")
    min_mentions: int | None = Field(default=None, ge=1)   # the field's word in the title, or at least this many times in title and abstract
    off_topic: list[OffTopicRule] = Field(default_factory=list)
    unless_title: str | None = None    # a title matching this is never off topic (it studies an effect, whatever else it mentions)
    keep_when_all: list[str] = Field(default_factory=list)   # all found = kept whatever the rules above say (a study in people); registered trials always are

    @field_validator("keep_when_all")
    @classmethod
    def _valid(cls, v):
        return _compiles(v)

    @field_validator("unless_title")
    @classmethod
    def _valid_one(cls, v):
        return v if v is None else _compiles([v])[0]


class NewsletterConfig(BaseModel):
    """Digital edition settings; `print_edition` holds the settings of the PDF made from the same edition."""
    title: str = "Research digest"
    subtitle: str = ""
    header_label: str = "Research briefing"   # the small capitals line above the title in the header band
    subject: str = "{title}: {date}"          # the email subject; {title} and {date} (for example October 30, 2026) are filled in
    recipients: list[str] = Field(default_factory=list)
    accent_color: str = "#1f5f8b"     # links, bars and section rules in the HTML edition; a #rrggbb colour
    edition_weekday: int | None = None   # the weekday an edition is dated (Monday is 0, Friday 4): a run before it is dated for the coming one. None = the day of the run
    deep_color: str = "#0b2545"       # the dark navy of the header band, the At a glance panel and the section strips; a #rrggbb colour
    priority_notes: dict[str, str] = Field(default_factory=lambda: {
        "core": "Leading journals of the field, which carry most of its literature. When an edition has to be limited in size, their publications rank slightly higher.",
        "targeted": "Journals of broader scope that publish work on the field only occasionally; they are searched for related work."})   # what each journal priority means, shown under the Monitored journals table
    greeting: str = "Hello,"
    introduction: str = "Here is this week's round-up of new research, grouped by topic. Papers whose full text we hold are marked."
    results_lead: str = "This week's papers:"
    no_abstract_heading: str = "Without an abstract"   # papers with no abstract of any kind are listed last in their section, under this heading
    closing: str = "That is everything for this week. Have a good weekend."
    signature: SignatureConfig | None = None
    app_link: AppLinkConfig | None = None   # the web application link box under At a glance (HTML and text)
    print_edition: PrintConfig = PrintConfig()
    footer: str = ""                  # a line at the very end of the edition, e.g. who prepared it
    lookback_days: int = 7            # normal window length: papers first stored in the last 7 days
    max_catchup_days: int = 14        # how far back a later edition looks: this week plus one more, so a paper held back once may return in the next edition and then drops out
    carryover_penalty: int = 3        # points taken off the ranking score of a paper first stored before the normal window (a carried-over paper), so only old papers with strong signals get in
    freshness: FreshnessConfig = FreshnessConfig()
    relevance: RelevanceConfig | None = None   # a stricter test than the field's gate, for the newsletter only
    ranking: RankingConfig = RankingConfig()
    caps: CapsConfig = CapsConfig()
    recheck_retraction_weeks: int = 8  # re-check papers sent in the last N weeks for a retraction before building
    summary_sentences: int = 2
    summary_words: int = 60          # target length of a model-written summary
    use_llm: bool = True             # still needs LLM_MODEL and LLM_API_KEY in the environment; otherwise the abstract extract is used
    summary_max_chars: int = 420
    font_px: int = 17                 # base size of the HTML edition
    section_titles: dict[str, str] = Field(default_factory=lambda: {
        "retractions": "Retractions and withdrawals", "direct": "Direct research", "mechanisms": "Related mechanisms (exploratory)",
        "preprints": "Preprints (not peer reviewed)", "trials": "Clinical trials registered"})

    @model_validator(mode="after")
    def _window_and_penalty(self) -> "NewsletterConfig":
        if self.max_catchup_days < self.lookback_days:
            raise ValueError("max_catchup_days must be at least lookback_days")
        if self.carryover_penalty < 0:
            raise ValueError("carryover_penalty must be 0 or more")
        if self.edition_weekday is not None and not 0 <= self.edition_weekday <= 6:
            raise ValueError("edition_weekday must be 0 (Monday) to 6 (Sunday), or left out")
        try:
            fields = [(name, spec, conv) for _, name, spec, conv in string.Formatter().parse(self.subject) if name is not None]
        except ValueError:
            fields = [("?", "", None)]
        if any(name not in ("title", "date") or spec or conv for name, spec, conv in fields):
            raise ValueError("subject may only use the plain placeholders {title} and {date}")
        for name in ("accent_color", "deep_color"):
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", getattr(self, name)):
                raise ValueError(f"{name} must look like #1f5f8b")
        return self


class ProfileConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")      # a misspelt key must be an error, not a setting that silently does nothing

    id: str
    name: str
    field: str
    language: str = "en"
    sources: list[str] = Field(default_factory=lambda: list(SOURCES))   # discovery sources this profile searches; left out = all of them
    monitor_journals: bool          # required: whether this profile follows journals ...
    monitor_researchers: bool       # ... and researchers. false: not searched, not scored, never mentioned
    subjects: list[str] | Literal["all"] = "all"
    digest: DigestConfig = DigestConfig()
    fulltext: FullTextConfig = FullTextConfig()
    newsletter: NewsletterConfig = NewsletterConfig()
    journals: list[JournalEntry] = Field(default_factory=list)
    researchers: list[ResearcherEntry] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _unmonitored_lists_are_empty(cls, data):
        """With monitoring off the list is dropped here, so nothing downstream (searches, scores, labels, filters) can use it."""
        if not isinstance(data, dict):
            return data
        off = {key: [] for key, flag in (("journals", "monitor_journals"), ("researchers", "monitor_researchers")) if data.get(flag) is False}
        return {**data, **off}

    @field_validator("sources")
    @classmethod
    def _known_sources(cls, v):
        if not v:
            raise ValueError("sources: name at least one, or leave the key out for all of them")
        bad = sorted(set(v) - set(SOURCES))
        if bad:
            raise ValueError("unknown sources %s (use %s)" % (bad, list(SOURCES)))
        return [k for k in SOURCES if k in v]      # one order everywhere, no repeats

    @model_validator(mode="after")
    def _monitored_lists_are_filled(self) -> "ProfileConfig":
        for flag, items in (("monitor_journals", self.journals), ("monitor_researchers", self.researchers)):
            if getattr(self, flag) and not items:
                raise ValueError(f"{flag} is true but the list is empty: fill it in or set it to false")
        return self

    @field_validator("journals", "researchers")
    @classmethod
    def _unique_keys(cls, v):
        keys = [x.key for x in v]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate key in %s" % [k for k in keys if keys.count(k) > 1])
        return v


def _load(path: Path) -> dict:
    with open(path, encoding="utf8") as fh:
        return yaml.safe_load(fh)


def load_field(config_dir: Path, field_id: str) -> FieldConfig:
    return FieldConfig.model_validate(_load(config_dir / "fields" / f"{field_id}.yaml"))


def load_profile(config_dir: Path, profile_id: str) -> tuple[ProfileConfig, FieldConfig]:
    profile = ProfileConfig.model_validate(_load(config_dir / "profiles" / f"{profile_id}.yaml"))
    field = load_field(config_dir, profile.field)
    if profile.subjects != "all":
        unknown = set(profile.subjects) - {s.code for s in field.subjects}
        if unknown:
            raise ValueError("profile %s selects unknown subjects %s" % (profile.id, sorted(unknown)))
    return profile, field


def selected_subjects(profile: ProfileConfig, field: FieldConfig) -> list[Subject]:
    if profile.subjects == "all":
        return list(field.subjects)
    chosen = set(profile.subjects)
    return [s for s in field.subjects if s.code in chosen]
