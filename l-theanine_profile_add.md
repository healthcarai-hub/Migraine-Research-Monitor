# Adding the L-theanine profile: TO-DO

Started 26 Nov 2026. Building started the same day; a ticked box is done and tested locally. Nothing is committed or deployed.

## Decisions

- A profile's source list never limits retraction checks (or the other follow-up lookups): they stay complete.
- L-theanine results go in the **same database** as Curt's, indexed by `profile_id`, with row level security (RLS) isolating the tenants.
- **One shared web app service** for all profiles; the access token decides which profile is seen.
- Full text is always stored when available, whatever a profile says. A profile's rule only decides whether it is printed.
- The weekly freshness check is per profile.

## TO-DO

- [x] **1. Optional `sources` list in each profile's YAML (global change)**

  Today every profile searches all five discovery sources: `pubmed`, `europepmc`, `crossref`, `openalex`, `ctgov`.

  - [x] Add an optional `sources:` field to the profile model (`domain/field_config.py`). Left out means all five, so current behaviour does not change.
  - [x] Reject unknown names and an empty list. A misspelt *key* (for example `source:`) is currently ignored without any error.
  - [x] Use the list in the search planner (`application/planner.py`). `collect --sources` should only narrow it further.
  - [x] Leave the follow-up lookups and retraction checks as they are.
  - [x] Add the field to `config/profiles/curt.yaml` and to every new profile.
  - [x] Make the newsletter's "Retrieval sources" list show only the profile's sources (today it shows all five unless one is switched off in the app).
  - [x] Check the web app's source filters and switches for the same thing.
  - [x] Tests and docs (`docs/REFERENCE.md`).

- [x] **2. Same database, isolated by `profile_id`, one shared web app**

  Where it stands: RLS is already on, but only to shut out Supabase's REST interface and to limit what the API may touch. The API roles' policies are `USING (true)`, so they see every profile's rows. The jobs connect as the owner, which bypasses RLS. The API serves one profile, named in `API_PROFILE`.

  Shared web app
  - [x] Tie each access token (read and admin) to a profile.
  - [x] Load, at startup, every profile a token names, not only `API_PROFILE`. (Not every file in `config/profiles/`: an unused, broken one should not stop the service.)
  - [x] Set the token's profile on each database transaction, for RLS to check.
  - [x] Show only that profile's name, filters, editions and switches in the web page.

  Isolation
  - [x] RLS policies for the API roles that match the transaction's profile; with none set, no rows. Rename `curt_api_read` and `curt_api_config` to neutral names (`infrastructure/db/roles.py`).
  - [x] Tables with `profile_id` (`profile_matches`, `issues`, `issue_items`, `newsletter_selections`, `runs`): filter on it directly.
  - [x] Tables without it (`papers`, `paper_fulltext`, `paper_summaries`, `paper_links`, `paper_hits`): papers stay shared and stored once; a profile sees one only through its own match (`paper_hits` through its own runs).
  - [x] Add an index on `runs.profile_id`. The other tables above already have indexes that start with `profile_id`.
  - [x] Test on real Postgres that one profile cannot read or change another's rows (SQLite has no RLS).

  Shared data that would cross between profiles
  - [x] "First seen" is stored per paper, so a paper Curt stored earlier looks old to L-theanine. Select by the profile's own match date (`profile_matches.first_matched_at`), and check Curt's selection does not change.
  - [x] The summary cache is not keyed by field, so a paper in both profiles reuses the summary written for whichever came first.

- [x] **3. Always store full text; decide printing per profile**

  - [x] Remove `fulltext.store_entitled_text`: set to false, it stops a text being stored today.
  - [x] Work out "may be printed" from the stored licence and rights using the reading profile's rule, instead of the single `paper_fulltext.print_allowed` value.
  - [x] Update what depends on that value: ranking, the "Full text available" label, the PDF, the web app and `fulltext --reapply-policy`.
  - [x] Tests: two profiles with different print rules see the same stored text differently.

  - [x] Also fetch full text for the content types a profile leaves out of its digest (deposits, datasets and so on): drop `exclude_types` from `fulltext_candidates` and `refresh_candidates`.
  - [x] Keep digest papers first in the queue, so the extra types cannot use up the per-run limit (`JOB_FULLTEXT_LIMIT`, 500).

- [x] **4. Weekly freshness check per profile**

  - [x] Give `status --max-age-hours` a `--profile` and count only that profile's collection runs (`cli.py`).
  - [x] Pass the profile from the weekly job (`jobs.py`).
  - [x] Test: a recent run for one profile does not satisfy the other.

- [x] **5. Ignore misleading phrases when matching subject words**

  - [x] Let a field file list phrases to ignore for a subject term, and apply them in `domain/gate.py`.
  - [x] For L-theanine: "focus" in "this review focuses on" and similar; "performance" in "high-performance liquid chromatography"; "stress" in "oxidative stress", drought, salt and other plant or cell stress.
  - [x] Tests: "improves focus" and "reduces stress" still count; the ignored phrases do not. Migraine matching does not change.

- [x] **6. `monitor_journals` and `monitor_researchers` in every profile (global change)**

  Curt: both `true`. L-theanine: both `false`. With both lists empty, the planner already makes six searches on the required words only (checked 26 Nov 2026).

  - [x] Add both fields to the profile model and require them, so every profile states them. Add them to `curt.yaml`.
  - [x] `true` with an empty list is an error.
  - [x] `false`: no searches for that kind, even if a list is filled in, and no score points for it.
  - [x] `false`: the newsletter does not mention that kind at all: the "From monitored journals or researchers" count, the At a glance table and its subtitle, the priority notes, and the "Monitored ..." label on a paper. With one `true` and one `false`, the wording names only the one in use.
  - [x] The same in the PDF (for a profile that has one) and in the web app's filters and switches.
  - [x] Each paper still shows the journal it was published in.
  - [x] Tests: all four true/false combinations; Curt's newsletter does not change.

- [x] **7. PDF on or off per profile, and no full-text numbers without it**

  The switch already exists: `newsletter.print_edition.enabled` (default `true`). With `false`, no PDF is attached and its texts are not written by the model.

  - [x] State it in every profile: `true` for Curt, `false` for L-theanine.
  - [x] When `false`, remove the full-text counts from the email and text versions: the preview line ("N with full text") and the "With full text available" count.
  - [x] Keep the "Full text available" label on each paper, and the introduction's "Papers whose full text we hold are marked" (owner). Only the counts go. The label follows TO-DO 8.
  - [x] Tests: a profile with the PDF off mentions no full-text count but still labels papers; Curt's counts stay.

- [x] **8. A full-text link on every paper that has one (all profiles)**

  Today a paper links to PubMed Central and to a free PDF only. Some papers with free full text can have no link to it.

  - [x] Use, in order: PubMed Central, the free PDF we actually read the text from, any other free PDF, then the publisher's free page.
  - [x] Check papers whose text came from a provider's machine interface (Springer Nature): that address is not one a reader can open, so link the article page.
  - [x] Full text behind a subscription, or not available: **no link and no "Full text available" label** (owner).
  - [x] Link and label always go together: show the label only when there is a link a reader can open for free. Today the label depends on whether we hold printable text, so it can appear with no link.
  - [x] Show both in the HTML and text versions.
  - [x] Tests, and a count on real data of papers with stored full text but no link.

## No code needed: a profile that wants every result

The "threshold" is the caps, which are already optional per profile. No new `threshold_use` or `threshold_score` fields. For ranked results with nothing held back:

```yaml
newsletter:
  caps:
    per_section: {}      # no section caps
    total: null
    max_html_kb: null    # Gmail clips emails over about 100 KB
  freshness:
    max_publication_age_days: null   # only if older papers should count too
```

Checked 26 Nov 2026: the settings load, and 200 test items were all kept, in score order. A full edition was not built. Model-written summaries still stop at `LLM_MAX_SUMMARIES_PER_RUN` (300); papers beyond that get an extract of the abstract.

## L-theanine field

L-theanine is **its own field**, with its own file in `config/fields/`.

- [x] Required word every search must contain: **`theanine`**, with `L-theanine`, `L theanine` and `Ltheanine` as synonyms (owner; replaces the earlier "`l-theanine` only").
- [x] Six subjects, all **Track A** (owner).
- [x] `focus`, `performance` and `stress` are search terms: they describe what l-theanine does (owner).
- [ ] Owner to review the draft search terms below.
- [x] Create `config/fields/l-theanine.yaml` from this section.
- [x] No journals or researchers for now: leave both blank (owner). The sources are searched on the required words; the subject terms only sort what is found.
- [x] Create the profile file in `config/profiles/`.

PubMed added 160 papers mentioning `theanine` in the 365 days to 26 Nov 2026 (about 3 a week).

### Required word

```yaml
gate:
  terms:
  - text: theanine        # also matches L-theanine and L theanine, with any kind of hyphen
    match: exact
    plain: theanine
  - text: ltheanine
    match: exact
    plain: ltheanine
```

Tested 26 Nov 2026: these two entries match every spelling tried, including the look-alike Unicode hyphens. No code change is needed.

### Subjects (draft terms, not yet tested on real results)

Terms match whole words, ignoring case (all-capital terms such as `GABA` must be in capitals), and a plural "s" or "es" is automatic. Subjects only sort papers that already contain the required word; they are never searched on their own. A paper matching several subjects is listed under the first one in this order.

| # | Subject | Draft terms |
|---|---|---|
| 1 | Cognition, Focus, and Performance | cognition, cognitive, focus, performance, memory, learning and memory, sustained attention, selective attention, attentional, concentration task, executive function, reaction time, vigilance, alertness, alpha wave, alpha power, EEG |
| 2 | Cardiovascular & Metabolic Findings | cardiovascular, blood pressure, hypertension, hypertensive, heart rate, heart rate variability, vascular, endothelial, cholesterol, lipid, triglyceride, glucose, insulin, obesity, body weight, metabolic syndrome, diabetes, diabetic |
| 3 | Stress, Mood, and Cortisol | stress, stressful, cortisol, anxiety, anxiolytic, depression, depressive, antidepressant, mood, HPA axis |
| 4 | Mechanism of Action | mechanism of action, neurotransmitter, glutamate, NMDA, AMPA, GABA, dopamine, serotonin, norepinephrine, BDNF, glutamine transporter, blood-brain barrier, neuroprotective, neuroprotection, antioxidant, oxidative stress, anti-inflammatory, signaling pathway, signalling pathway |
| 5 | Sleep & Relaxation | sleep, sleep quality, sleep latency, insomnia, actigraphy, polysomnography, relaxation, relaxing, relaxed, calming, sedative |
| 6 | Formulation, Source, and Quality | Camellia sinensis, green tea, tea leaves, matcha, biosynthesis, fermentation, enzymatic synthesis, extraction, purification, formulation, encapsulation, nanoparticle, bioavailability, pharmacokinetic, stability, purity, quantification, HPLC, adulteration, authentication, dietary supplement |

**Decided: ignore the misleading phrases (TO-DO 5).** The required word does not stop these three words matching in another sense. In the 160 recent PubMed papers (title and abstract, counted by phrase patterns, not read one by one):

| Word | Papers that match | Match only in another sense | Typical other sense |
|---|---|---|---|
| focus | 5 | 4 | "this review focuses on" |
| performance | 18 | 2 | "high-performance liquid chromatography" |
| stress | 38 | 13 | "oxidative stress", drought or salt stress |

## Newsletter wording

Curated for **Taiyo International**. Greeting and introduction are the owner's words (a full stop added at the end); the subject follows Curt's, with L-theanine in place of Migraine.

```yaml
newsletter:
  subject: "This Week in L-theanine Research — {date}"
  greeting: "Good morning,"
  introduction: "Here’s the Friday wrap-up of this week’s research curated for Taiyo International. The most relevant items have been pulled by our scraper agent and sorted by category."
  edition_weekday: 4     # dated Friday, to match "Friday wrap-up"
```

Confirmed by the owner:

```yaml
  title: Weekly L-theanine Research Digest
  results_lead: ""       # the introduction already leads into the list
  closing: "That's everything for this week. Wishing you a happy weekend."
  signature:
    name: Healthcar AI Research Team
    disclaimer: "This message is confidential and intended only for its recipient."
  footer: "Prepared for Taiyo International by the Healthcar AI Research Team."
```

## Also confirmed

- Profile id: `taiyo`.
- Build time: the same Thursday evening as Curt, as a separate job.
- Recipient: given by the owner on 26 Nov. Set it as `NEWSLETTER_RECIPIENTS` on the `taiyo-weekly` service; the address is deliberately not written in the repository. The `NEWSLETTER_RECIPIENTS` setting overrides the profile's list, so the Taiyo job must not inherit Curt's value.

## Built 26 Nov 2026 (not committed, not deployed)

- 602 offline tests pass; the 11 PDF tests that need the PDF libraries pass inside the Docker image.
- Row isolation checked on a throwaway local Postgres (every table, reads and writes, through the web app).
- Release steps: `DEPLOYMENT.md`, section 7.
- Full text held but no link: none in a local copy of 67 stored texts. Not counted on the live database.
- Curt's edition from local data: same 35 papers, same order and scores. Links are now one "Free full text" per paper, and "Full text available" counts papers a reader can open (29 in that edition; it was 14, the texts we held).

## To look at after a trial run

The L-theanine trial (26 Nov 2026, one week, 8 papers collected, 4 in the edition) was mostly passing mentions: tea processing, tea growing and an E. coli engineering paper. Possible tightening, owner to decide: require theanine in the title, or at least two mentions, and test it on a few months of results.

## Relevance filter (built 26 Nov 2026: `newsletter.relevance` in `config/profiles/taiyo.yaml`, newsletter only)

- Tea research **counts**, including farming and processing (owner, later on 26 Nov; replaces "Taiyo does not care about tea agriculture or processing"). The two tea rules were removed; passing mentions and other crops are still left out.
- With tea research in: 35 of 76 kept over two months: `outputs/taiyo-filter-comparison/two_months_with_tea_research.csv`.
- **Passing mentions count** (owner, later on 26 Nov): `min_mentions` removed. Suntheanine and the chemical names were added to the field's required words.
- Trials of mixed supplements that include L-theanine **do count** (owner).
- Compared with the owner's Google Scholar alerts (1 Aug to 25 Nov 2026, `"l-theanine"`): `outputs/taiyo-filter-comparison/scholar_comparison.csv`.
- [x] Fixed the two mistakes that comparison showed (a Huntington's disease study dropped, a seed germination study kept).
- Fresh two-month run: 76 eligible, 19 kept: `outputs/taiyo-filter-comparison/two_months_after_filter.csv`. The patterns were tuned on these papers; check again on new weeks.
- [ ] Owner to decide: also hide filtered-out papers in the web app? Drop a study of theanine against a pear fungus?
- Two-month comparison of filters: `outputs/taiyo-filter-comparison/papers.csv` (76 papers, judged from titles and theanine sentences).
