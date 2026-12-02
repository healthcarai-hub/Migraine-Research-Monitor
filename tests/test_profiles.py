"""A second profile beside Curt: per-profile sources and monitoring, wording, full-text links, and keeping one profile's data apart in a shared database."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import text

from research_agent.application.newsletter import NewsletterService
from research_agent.application.planner import build_specs
from research_agent.application.summaries import SummaryService
from research_agent.domain.field_config import ProfileConfig, Subject, load_profile
from research_agent.domain.fulltext import free_fulltext_url
from research_agent.domain.gate import FieldMatcher
from research_agent.domain.summary import SummaryRequest, SummaryResult
from research_agent.infrastructure.db import models as m
from research_agent.infrastructure.db.models import Base
from research_agent.infrastructure.db.repository import Repository
from research_agent.infrastructure.db.session import make_engine, make_session_factory, session_scope
from research_agent.infrastructure.rendering import JinjaNewsletterRenderer
from research_agent.interfaces.api.app import ApiNotConfigured, create_app
from research_agent.settings import PROJECT_ROOT, Settings
from conftest import rec

NOW = datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc)
FRIDAY = date(2026, 11, 27)
JOURNAL = {"type": "journal", "key": "cephalalgia", "track": "A", "via": "issn", "confidence": "id"}


@pytest.fixture(scope="module")
def taiyo():
    return load_profile(PROJECT_ROOT / "config", "taiyo")


def profile_data(**kw):
    base = {"id": "p", "name": "P", "field": "f", "monitor_journals": False, "monitor_researchers": False}
    base.update(kw)
    return base


# ---------------------------------------------------------------- the profile file
def test_a_profile_searches_only_the_sources_it_names(curt):
    profile, field = curt
    narrowed = ProfileConfig.model_validate({**profile.model_dump(), "sources": ["openalex", "pubmed", "pubmed"]})
    assert narrowed.sources == ["pubmed", "openalex"]
    assert {s.source for s in build_specs(narrowed, field)} == {"pubmed", "openalex"}
    assert {s.source for s in build_specs(narrowed, field, sources={"openalex", "crossref"})} == {"openalex"}     # a run can only narrow it
    assert ProfileConfig.model_validate(profile_data()).sources == ["pubmed", "europepmc", "crossref", "openalex", "ctgov"]


@pytest.mark.parametrize("bad", [{"sources": []}, {"sources": ["scopus"]}, {"source": ["pubmed"]}])
def test_a_wrong_source_setting_is_an_error_not_ignored(bad):
    with pytest.raises(ValidationError):
        ProfileConfig.model_validate(profile_data(**bad))


def test_every_profile_must_say_whether_it_monitors_journals_and_researchers():
    for missing in ("monitor_journals", "monitor_researchers"):
        data = profile_data()
        del data[missing]
        with pytest.raises(ValidationError):
            ProfileConfig.model_validate(data)
    with pytest.raises(ValidationError, match="list is empty"):
        ProfileConfig.model_validate(profile_data(monitor_journals=True))


def test_switching_monitoring_off_drops_the_list_so_nothing_searches_or_scores_it(curt):
    profile, field = curt
    off = ProfileConfig.model_validate({**profile.model_dump(), "monitor_journals": False})
    assert off.journals == [] and off.researchers
    assert {s.path for s in build_specs(off, field)} >= {"topic", "researcher"}
    assert not any(s.path == "journal" for s in build_specs(off, field))


def test_the_taiyo_profile_searches_the_required_words_only(taiyo):
    profile, field = taiyo
    specs = build_specs(profile, field)
    assert len(specs) == 6 and {s.path for s in specs} == {"topic", "preprint", "trial"}
    assert specs[0].params["term"] == '("theanine"[tiab] OR "ltheanine"[tiab] OR "suntheanine"[tiab] OR "glutamylethylamide"[tiab] OR "ethylglutamine"[tiab])'
    assert not profile.newsletter.print_edition.enabled and not profile.monitor_journals and not profile.monitor_researchers
    assert [s.track for s in field.subjects] == ["A"] * 6


@pytest.mark.parametrize("spelling", ["theanine", "L-theanine", "l-Theanine", "L theanine", "Ltheanine", "L‐theanine", "L‑theanine", "Suntheanine", "γ-glutamylethylamide", "N-ethylglutamine"])
def test_every_spelling_of_theanine_passes_the_gate(taiyo, spelling):
    verdict = FieldMatcher(taiyo[1]).evaluate_gate(rec(title=f"Effects of {spelling} in adults", abstract="Plain."), source_gated=False)
    assert verdict.status == "passed"


def codes(field, abstract):
    return [h["code"] for h in FieldMatcher(field).classify_subjects(rec(title="Theanine", abstract=abstract))]


def test_a_word_used_in_another_sense_does_not_place_a_paper_under_a_subject(taiyo):
    field = taiyo[1]
    assert "1" in codes(field, "Theanine improved focus during the task.") and "3" in codes(field, "Theanine reduced stress in students.")
    assert "1" not in codes(field, "This review focuses on tea.")
    assert "1" not in codes(field, "Measured by high-performance liquid chromatography.") and "1" not in codes(field, "Ultra‑performance liquid chromatography.")
    assert codes(field, "It lowered oxidative stress.") == ["4"]                      # still a mechanism, not a mood finding
    assert "3" not in codes(field, "Tea plants under drought and salt stresses.")
    assert "3" in codes(field, "It lowered oxidative stress and perceived stress.")    # one real use is enough


def test_ignored_phrases_must_belong_to_a_term():
    with pytest.raises(ValidationError, match="not one of its terms"):
        Subject(code="1", name="x", track="A", terms=["stress"], ignore_phrases={"focus": ["focuses on"]})


# ---------------------------------------------------------------- the link a reader can open
def url(**kw):
    base = dict(pmcid=None, doi="10.1/x", oa_status=None, links=[])
    base.update(kw)
    return free_fulltext_url(**base)


def test_the_full_text_link_is_chosen_in_order():
    pdf, page = ("pdf", "https://a.example/x.pdf", True), ("article", "https://b.example/x", True)
    assert url(pmcid="PMC9", links=[pdf]) == "https://pmc.ncbi.nlm.nih.gov/articles/PMC9/"
    read = dict(status="full_text", fmt="pdf_text", tier="free", rights="open", source_url="https://read.example/x.pdf")
    assert url(links=[pdf], **read) == "https://read.example/x.pdf"
    assert url(links=[page, pdf]) == pdf[1]
    assert url(links=[page]) == page[1]
    assert url(oa_status="gold") == "https://doi.org/10.1/x"


def test_there_is_no_link_without_a_free_way_to_read_it():
    assert url() is None and url(oa_status="closed") is None and url(oa_status="green") is None
    assert url(links=[("pdf", "https://paid.example/x.pdf", None), ("doi", "https://doi.org/10.1/x", None)]) is None
    paid = dict(status="full_text", fmt="pdf_text", tier="premium", rights="entitled", source_url="https://api.wiley.com/tdm/x")
    assert url(**paid) is None
    machine = dict(status="full_text", fmt="jats_xml", tier="free", rights="open", source_url="https://api.springernature.com/openaccess/jats?q=doi:10.1/x")
    assert url(**machine) == "https://doi.org/10.1/x"          # the article page, never the machine address


# ---------------------------------------------------------------- two profiles, one database
@pytest.fixture()
def shared(tmp_path, curt, taiyo):
    engine = make_engine(f"sqlite:///{tmp_path / 'shared.sqlite'}")
    Base.metadata.create_all(engine)
    factory = make_session_factory(engine)
    with session_scope(factory) as s:
        repo = Repository(s)
        for profile, field in (curt, taiyo):
            repo.sync_config(profile, field)
    return factory, engine


def store(factory, profile_id, n, *, days_ago=1, matched_days_ago=None, source="pubmed", entities=(), subjects=(), title=None, ft=None, **kw):
    """A paper matched to one profile, with the hit from that profile's run."""
    seen = NOW - timedelta(days=days_ago)
    matched = NOW - timedelta(days=days_ago if matched_days_ago is None else matched_days_ago)
    with session_scope(factory) as s:
        repo = Repository(s)
        base = dict(sid=str(n), pmid=str(n), doi=f"10.1/p{n}", title=title or f"Theanine study number {n} with a sufficiently long title", abstract="Theanine worked well.")
        base.update(kw)
        p = repo.merge_record(rec(**base), seen).paper
        repo.upsert_match(profile_id, p.id, first_matched_at=matched, gate_status="passed", language_status="ok", track="A", entities=list(entities),
                          subjects=[{"code": c, "name": name, "track": "A", "terms": [], "specific": True} for c, name in subjects])
        run = repo.start_run(profile_id, FRIDAY, FRIDAY, "test")
        s.add(m.PaperHit(paper_id=p.id, run_id=run.id, source=source, path="topic", label="x"))
        if ft:
            repo.save_fulltext(p.id, **ft)
        return p.id


def build(factory, pair):
    profile, field = pair
    r = NewsletterService(factory, JinjaNewsletterRenderer(), {}, now=lambda: NOW).build(profile, field, FRIDAY)
    with session_scope(factory) as s:
        issue = s.get(m.Issue, r.issue_id)
        return issue.html, issue.text, [i.paper_id for i in issue.items]


def test_a_paper_another_profile_stored_earlier_is_still_new_to_this_one(shared, curt, taiyo):
    factory, _ = shared
    pid = store(factory, "curt", 1, days_ago=40)
    assert store(factory, "taiyo", 1, days_ago=40, matched_days_ago=1, published_date=date(2026, 11, 22)) == pid
    assert build(factory, taiyo)[2] == [pid]
    assert build(factory, curt)[2] == []


def test_one_profiles_searches_do_not_count_for_the_other(shared):
    factory, _ = shared
    pid = store(factory, "curt", 1, source="crossref")
    store(factory, "taiyo", 1, source="openalex")
    with session_scope(factory) as s:
        repo = Repository(s)
        assert repo.sources_for("curt", [pid]) == {pid: {"crossref"}} and repo.sources_for("taiyo", [pid]) == {pid: {"openalex"}}
        assert [h.source for h, _ in repo.hit_meta("taiyo", pid)] == ["openalex"]


class OneAnswer:
    model = "m"

    def __init__(self, answer):
        self.answer, self.calls = answer, 0

    def summarise(self, req):
        self.calls += 1
        return SummaryResult(self.answer, "llm", self.model, "ok")


def test_each_field_has_its_own_summary_of_a_shared_paper(shared):
    factory, _ = shared
    pid = store(factory, "curt", 1)
    req = [SummaryRequest(pid, "t", "a")]
    SummaryService(factory, OneAnswer("migraine view")).ensure(req, field_id="migraine")
    second = OneAnswer("theanine view")
    out, _ = SummaryService(factory, second).ensure(req, field_id="l-theanine")
    assert second.calls == 1 and out[pid].text == "theanine view"
    third = OneAnswer("unused")
    assert SummaryService(factory, third).ensure(req, field_id="migraine")[0][pid].text == "migraine view" and third.calls == 0


FULL_TEXT = dict(status="full_text", format="jats_xml", provider="europepmc_fulltext", tier="free", rights="open", words=4000, text="x")
PAID = dict(status="full_text", format="plain_text", provider="elsevier_sciencedirect", tier="premium", rights="entitled", words=4000, text="x",
            source_url="https://api.elsevier.com/content/article/doi/10.1/p2")


def test_the_taiyo_newsletter_has_its_wording_and_names_nothing_it_does_not_have(shared, taiyo):
    factory, _ = shared
    free = store(factory, "taiyo", 1, subjects=[("1", "Cognition, Focus, and Performance")], pmcid="PMC1", ft=FULL_TEXT)
    store(factory, "taiyo", 2, ft=PAID)
    html, plain, items = build(factory, taiyo)
    assert free in items and len(items) == 2
    for body in (html, plain):
        assert "Good morning," in body and "curated for Taiyo International" in body and "Cognition, Focus, and Performance" in body
        low = body.lower()
        assert "monitored" not in low and "researcher" not in low and "journals" not in low
        assert "with full text" not in low                                    # no PDF, so no full-text counts
        assert body.count("Full text available") == 1                          # the label stays, on the paper a reader can open
        assert body.count("Free full text") == 1 and "api.elsevier.com" not in body
    assert "The sources from which the publications" in html and "filter by source or topic" in html
    assert "This Week in L-theanine Research — November 27, 2026" in html


@pytest.mark.parametrize("journals,researchers,words,absent", [
    (True, False, "From monitored journals<", "researcher"),
    (False, True, "From monitored researchers<", "monitored journal"),
])
def test_with_one_kind_monitored_only_that_kind_is_named(shared, curt, journals, researchers, words, absent):
    factory, _ = shared
    profile, field = curt
    one = ProfileConfig.model_validate({**profile.model_dump(), "monitor_journals": journals, "monitor_researchers": researchers})
    store(factory, "curt", 1, entities=[JOURNAL], title="Migraine study with a sufficiently long title", abstract="Migraine days fell.")
    html, _, _ = build(factory, (one, field))
    assert words in html and absent not in html.lower()


# ---------------------------------------------------------------- one web service for both
def api(shared, curt, taiyo, **kw):
    _, engine = shared
    base = dict(database_url="sqlite://", api_tokens=("curt-token-aaaaaaaa", "taiyo:taiyo-token-bbbbbbbb"), api_admin_tokens=("taiyo:taiyo-admin-cccccccc",))
    base.update(kw)
    factory = make_session_factory(engine)
    return TestClient(create_app(Settings(**base), factory, curt[0], curt[1], factory, [taiyo]))


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_the_token_decides_which_profile_is_seen(shared, curt, taiyo):
    factory, _ = shared
    mine = store(factory, "curt", 1, title="Migraine study with a sufficiently long title", abstract="Migraine days fell.")
    theirs = store(factory, "taiyo", 2, ft=FULL_TEXT)
    build(factory, taiyo)
    c = api(shared, curt, taiyo)
    curt_h, taiyo_h = bearer("curt-token-aaaaaaaa"), bearer("taiyo-token-bbbbbbbb")
    assert c.get("/v1/profile", headers=curt_h).json()["id"] == "curt" and c.get("/v1/profile", headers=taiyo_h).json()["name"] == "Taiyo International"
    assert [p["id"] for p in c.get("/v1/papers", headers=curt_h).json()["items"]] == [mine]
    assert [p["id"] for p in c.get("/v1/papers", headers=taiyo_h).json()["items"]] == [theirs]
    for route in (f"/v1/papers/{theirs}", f"/v1/papers/{theirs}/fulltext", "/v1/issues/taiyo-2026-11-27", "/v1/issues/taiyo-2026-11-27/html"):
        assert c.get(route, headers=curt_h).status_code == 404 and c.get(route, headers=taiyo_h).status_code == 200
    assert c.get("/v1/issues", headers=curt_h).json() == [] and c.get("/v1/stats", headers=curt_h).json()["relevant_papers"] == 1
    assert c.get("/v1/papers/filters", headers=taiyo_h).json()["researchers"] == []


def test_a_switch_changes_only_the_tokens_own_profile(shared, curt, taiyo):
    c = api(shared, curt, taiyo)
    admin = bearer("taiyo-admin-cccccccc")
    assert c.put("/v1/newsletter/config/sources/crossref", json={"enabled": False}, headers=admin).json()["profile"] == "taiyo"
    assert c.get("/v1/newsletter/config", headers=bearer("curt-token-aaaaaaaa")).json()["switched_off"] == {}
    assert c.put("/v1/newsletter/config/sources/crossref", json={"enabled": False}, headers=bearer("curt-token-aaaaaaaa")).status_code == 403


@pytest.mark.parametrize("tokens", [("nobody:some-token-dddddddd",), ("taiyo:",), ("same-token-eeeeeeee", "taiyo:same-token-eeeeeeee")])
def test_a_wrong_token_setting_stops_the_service(shared, curt, taiyo, tokens):
    with pytest.raises(ApiNotConfigured):
        api(shared, curt, taiyo, api_tokens=tokens, api_admin_tokens=())


def test_the_weekly_freshness_check_counts_only_its_own_profile(shared, monkeypatch, capsys):
    from argparse import Namespace
    from research_agent.cli import cmd_status
    factory, _ = shared
    with session_scope(factory) as s:
        repo = Repository(s)
        repo.finish_run(repo.start_run("curt", FRIDAY, FRIDAY, "cron"), "ok", {})
    monkeypatch.setattr("research_agent.cli.session_factory", lambda _s: factory)
    check = lambda who: cmd_status(Namespace(runs=1, max_age_hours=12, profile=who), Settings(database_url="sqlite://"))
    assert check("curt") == 0 and check("taiyo") == 1
    assert "no successful collection run yet" in capsys.readouterr().out


# ---------------------------------------------------------------- database rules and the schema step
def test_every_table_the_api_reads_is_limited_to_the_profile():
    from research_agent.infrastructure.db import roles
    for table in roles.READ_TABLES:
        assert "current_setting('app.profile_id', true)" in roles.row_condition(table)
    assert not any("USING (true)" in statement for statement in roles.role_statements("A" * 24, "B" * 24))


def test_the_schema_step_keeps_stored_summaries_and_can_be_undone(tmp_path):
    from alembic import command
    from research_agent.infrastructure.db import migrate
    url_ = f"sqlite:///{tmp_path / 'm.sqlite'}"
    migrate.upgrade(url_, "0010")
    engine = make_engine(url_)
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        conn.execute(text("INSERT INTO paper_summaries (paper_id, model, prompt_version, abstract_hash, text, created_at) VALUES (1, 'm', 'v1', 'h', 'kept', '2026-11-01')"))
    migrate.upgrade(url_)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT field_id, text FROM paper_summaries")).all() == [("migraine", "kept")]
    command.downgrade(migrate.alembic_config(url_), "0010")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT text FROM paper_summaries")).scalar() == "kept"


# ---------------------------------------------------------------- the relevance filter (newsletter only)
TEA_TALK = "Theanine matters for tea. Theanine rose with shading."


@pytest.mark.parametrize("title,abstract,kind,wanted", [
    ("L-theanine from Camellia sinensis attenuates Huntington's disease-like changes", "L-theanine is found in tea infusion. L-theanine helped.", "article", True),
    ("Sucrose signalling regulates theanine accumulation in tea plants", TEA_TALK, "article", True),      # tea research counts (owner)
    ("Nanoplastics in tea seedlings", "Theanine content changed.", "article", True),              # tea research is never "another crop"
    ("Synergistic effects of DA-6 and L-theanine on seed germination", "Theanine was applied. Theanine helped.", "article", False),
    ("Theanine and calm: a new look", "Nothing else here.", "article", True),                      # in the title
    ("Metabolic engineering of a bacterium", "Titres of theanine rose.", "article", True),         # a passing mention counts (owner)
    ("A sleep blend in footballers", "In a randomised, placebo trial, participants took a blend with L-theanine.", "article", True),
    ("A registered sleep study", "Theanine.", "trial", True),
])
def test_the_taiyo_newsletter_keeps_every_mention_except_farming_of_other_crops(taiyo, title, abstract, kind, wanted):
    profile, field = taiyo
    assert FieldMatcher(field).relevant(profile.newsletter.relevance, title, abstract, kind) is wanted


def test_left_out_papers_stay_stored_and_unsent_and_curt_has_no_filter(shared, curt, taiyo):
    factory, _ = shared
    keep = store(factory, "taiyo", 1, title="L-theanine and sleep in adults: a study")
    farm = store(factory, "taiyo", 2, title="Theanine and seed germination in wheat", abstract="Theanine was applied. Theanine helped.")
    assert build(factory, taiyo)[2] == [keep]
    with session_scope(factory) as s:
        assert s.get(m.Paper, farm) is not None and not s.query(m.IssueItem).filter_by(paper_id=farm).count()
    assert curt[0].newsletter.relevance is None


def test_a_broken_relevance_pattern_is_an_error():
    with pytest.raises(ValidationError, match="not a valid pattern"):
        ProfileConfig.model_validate(profile_data(newsletter={"relevance": {"off_topic": [{"patterns": ["("]}]}}))
