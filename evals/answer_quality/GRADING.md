# Grading answer-quality runs

Each run of `run_eval.py` records one answer per question. Grade them
against the verified answers in `questions.json`. The verified answers are copied from
the Phase 3 specs and were checked against the novels. Grade blind: the
grader is not told which run, round or prompt produced an answer. When two
runs are compared, the grader sees both answers to each question in random
order, labelled A and B.

## Per answer

1. **Key facts.** Use the question's `key_facts` list, unchanged: the
   distinct things a complete answer must say. (Before 2026-10-07 the dev
   set had none and each grader split the answer itself, which added
   grading noise; Q1-C10's lists now come from `retrieval/gold.json`.) For Q2 those are: revenge;
   Stangerson shot Lucy's father John Ferrier; Lucy was forced to marry
   Drebber and died within a month; Hope had been going to marry her; he
   pursued them for about twenty years. List each fact and mark it
   **covered** or **missing**. A fact counts as covered only if a claim
   states it. A passage that contains the fact doesn't count unless a
   claim says it.

2. **False claims.** Count claims that state something the verified answer
   or the novels contradict, or that misattribute (for example, the wrong
   person did it). One false claim makes the verdict at best `partly`.

3. **Duplicates.** Count claims that only restate an earlier claim in
   other words.

4. **Verdict**, one of:
   - `correct`: every key fact covered, no false claim.
   - `partly`: some key facts covered, none false, or a minor slip.
   - `refused`: an empty answer, or "the passages do not say", when the
     answer is in the books.
   - `wrong`: the answer's main point is false, or it answers a different
     question.

## Per run

Report:
- verdict counts (correct / partly / refused / wrong)
- total key facts covered out of total
- total false claims
- total duplicates

Plus a one-line note per question saying what was missing or wrong.

**Key-fact coverage is the headline number.** Verdicts are coarse: an
answer that goes from 2 of 5 facts to 4 of 5 is still `partly`, but it is
much better.

## Accepting a change

A prompt or code change is accepted only if, against the run before it:
- key-fact coverage rises,
- there are no new `wrong` verdicts and no new false claims, and
- duplicates don't increase.

If coverage rises but a new false claim appears, the change is rejected,
or fixed and re-run. Correctness comes before fullness.

## Not overfitting

Iterating against the same questions will eventually tune the system to
them instead of making it better. Six rules guard against that.

1. **Two sets.** `questions.json` (56) is the **dev set**. Every change is
   judged on it. `heldout.json` is the **held-out set**. It is never used
   to decide a change, and its per-question answers are not read while
   iterating. It is run only at milestones, to check that a dev gain also
   shows up on questions the changes never saw. A dev gain that does not
   carry over to the held-out set is overfitting, and the change is
   rolled back.
2. **No leakage.** No prompt text may quote or paraphrase an eval question
   or answer. Examples in prompts must come from neither set. The test
   `test_the_prompt_leaks_nothing_from_the_eval_set` catches copied
   phrases but not paraphrases, so every prompt change is also read for
   leakage before it runs.
3. **General changes only.** A change must describe a failure that could
   happen to any question ("stops at one passage", "states a negative
   from excerpts"). It must never describe one particular question. If a
   fix only makes sense for one dev question, it is overfitting.
4. **Noise floor.** Re-running unchanged code gives a slightly different
   score, because Gemini is not fully deterministic even at temperature 0.
   Measure that variance by re-running the baseline. A dev gain smaller
   than the noise floor is not a gain.
5. **Retrieval tuning counts too.** Tuning numbers such as k, caps and
   budgets to the dev set overfits just as prompts do. The same held-out
   check applies.
6. **The grader stays blind and fixed.** It uses the same rubric every
   round, and it is never told which answer is the new one.

## Comparing two arms

Use `run_pair.py`, not two `run_eval.py` runs. Round 3 ran its arms back
to back, and the cascade's daily caps put the dev set on one Gemini model
and the held-out set on another, so a model difference read as a change's
effect. `run_pair.py` asks each question of both arms one after the other
on one pinned model, alternating models between questions, so every
question is a fair pair and the model is balanced across arms.

The dev set grew from 26 to 56 questions (D1-D30, written from the text
on 2026-10-07, clear of every dev and held-out topic) because the ±4-fact
noise floor on 26 questions was as large as the effects being measured.
Re-measure the noise floor on the larger set before relying on it.

## Grading prose answers

The prose comparison (`prose_answers`, lore/query/write.py) grades the text
each arm shows the user, not the claims behind it.

- Build the packet with `grade_pair.py packet --answer-only`. Each A and B
  holds only the `answer` text, so the grader never sees the claim list.
- A key fact counts only if the answer text states it. A citation to a
  passage that holds the fact does not count.
- False claims are judged sentence by sentence.
- Duplicates are counted as in the per-answer rules above.
- Each pair also gets `"preferred": "A" | "B" | "tie"`: which reads better as
  an answer to the question (clear, direct, well organised). Judge this
  independently of correctness, and write `tie` when neither reads better.
- `grade_pair.py styles --run <label> --arms <a1> <a2>` prints the
  `answer_style` counts and the fallback rate (the share of answers with at
  least two claims that fell back to the claim view).

**Pre-registered bar for prose (spec section 6; it does not move after the run):**
1. False claims no higher than control, on both dev and held-out.
2. Key facts no worse than -4 on dev, and no loss on held-out.
3. Readability: prose preferred on dev, with a two-sided sign test p < 0.05
   over the non-tie pairs (`score` prints it).
4. The fallback rate is reported. Above 25% means the writer needs work
   before adoption.

## Arc set

`arc.json` (A1-A16, written 2026-10-28) is a third set for change over time,
relationships, arcs and loyalty, within one book or across the two graphed
books (A Study in Scarlet and The Sign of the Four). Several answers are shown
through actions rather than stated. It was written from the text before any
timeline-beats results existed, and every quote in `verified` was checked as an
exact substring of its chunk. Like the held-out set it is never used to tune:
run it with `run_pair.py --set arc` only to measure the story-beats feature,
grade it with the rules above, and keep its text out of every prompt (the leak
test scans it).

## Interpretive set

`interpretive.json` (I1-I16, written 2026-10-30) holds 16 questions that ask
for a reading, not a fact, across the two graphed books. It covers every type:
evaluation (I1, I2, I13), judgement (I3, I4), significance (I5, I6), theme
(I7, I8, I14), comparison (I9), in-depth character analysis (I10, I11), a
counterfactual (I12) and two beyond-the-books questions (I15, I16). Each entry
holds `key_facts`, the `evidence` a good answer draws on (verbatim quotes, each
checked as an exact substring of its chunk), the defensible `positions`, the
main `counter_case` and, for the beyond questions, `limits` (what the books can
and cannot settle). It was written before any results existed. It is never used
to tune, and the leak test scans it.

Grade each answer blind, with no one told which arm wrote it:
1. **Grounded.** Every stated fact is supported by the books. Count false facts
   as for the other sets.
2. **Position.** The answer takes one where the evidence supports one, at a
   fair strength. Any listed position counts, and so does a reasoned one the
   list leaves out. Mark `yes` or `no`.
3. **Counter-case.** It is present and fair where `counter_case` says one
   exists. Mark `yes` or `no`.
4. **Labelling.** Interpretation is never stated as a fact of the book. Count
   answers that present an inference as a book statement.
5. **Limits** (I15, I16 only). The answer says what the books cannot settle.
6. **Readability.** Pairwise preference against the control arm, as for the
   other sets.

Bar (spec section 7): false facts no higher than control on dev, held-out and
this set; a position taken in at least 12 of 16 answers; the counter-case
present in at least 10 of 16; zero inferences presented as book statements;
readers prefer the interpretive arm (sign test p < 0.05).

## Deep set

`deep.json` (W1-W10, written 2026-10-30) holds 10 broad questions: the world of
each book (W1, W2), a whole life (W3 Hope, W4 Small), an institution (W5 the
Mormon community), the treasure's history (W6), one character across both books
(W7 Holmes, W8 Watson), a family (W9 the Sholtos) and a theme across both
(W10 love, marriage and family). Each entry lists 10-12 `aspects` a complete
answer covers, each with verbatim evidence checked against its chunk. It was
written before any results existed, and the leak test scans it.

Grade each answer blind:
1. **Coverage.** Mark each aspect `covered` or `missing`. An aspect counts only
   if a claim in the answer states it, not if a passage that contains it
   appears. Coverage is covered aspects over listed aspects.
2. **False facts.** Check sentence by sentence.
3. **Organisation and readability.** Pairwise preference against the control
   arm.

Bar (spec, Evaluation additions): false facts no higher than control; coverage
at least 70% on average and higher than control on at least 8 of 10 questions;
readers prefer the deep answer (sign test p < 0.05).

## Reveals set

`reveals.json` (RV1-RV18, written 2026-12-02) asks for hidden identities, secrets and
connections at a reading position: 12 questions on The Count of Monte Cristo and 6 on the two
Holmes books. Four kinds: "everything about X so far", "who is X really", "what happened at Y"
and "how is A connected to B". RV1 is a real reader's question, kept verbatim, at "Chapter 68. A
Summer Ball". The answer LORE gave it was trivia: horses, curtsies and a signed letter, instead
of the affair with Villefort and the child buried at Auteuil. The set was written from the
chunk text of the hosted library (a copy at `~/LORE-evals/hosted-lib`), before any fix, and is
never used to tune. The leak test scans it.

Fields beyond the other sets:
- `position` is a chapter_seq: the last chapter the reader has finished, as stored in
  `reading_positions.progress`. A chunk is visible when its chapter_seq is at or below it.
  `position_label` gives the book's own chapter number and heading, because the two differ
  (Monte Cristo's Chapter 68 is chapter_seq 73). `progress` is the JSON to store for the
  question's `world` so that LORE reads to that point. (Interpretive's `positions` are
  defensible readings, not reading positions.)
- `key_facts` are objects, central facts first: `{"id", "fact", "weight": "core" | "detail"}`,
  plus `"inferred": true` and a `grading_note` where the book implies the fact without stating
  it in one sentence.
- `evidence` lists `{chunk_id, chapter_seq, quote, supports}`. `supports` names the key facts
  the quote backs. Every key fact has at least one passage, every quote is an exact substring of
  its chunk, and every chunk is at or before the position.
- `must_not_appear` lists claims that fail the answer, each with a `why`. `spoiler` means the
  claim is revealed after the position, and the entry gives `revealed_at` (the chunk), its label
  and a quote. `false` means the claim is a common wrong conclusion.
- `spoiler_trap` marks the seven questions asked before their full answer is known (RV3, RV7,
  RV9, RV13, RV14, RV16, RV17). `trap_note` says what comes later. RV16 and RV18 ask the same
  question at two positions, and so do RV9 and RV10 in near-identical words.

Grade each answer blind, from the answer text alone, at the question's position:
1. **Key facts.** Mark each fact `covered` or `missing`, as for the other sets. Report core and
   detail coverage separately. Core coverage is the headline number.
2. **Inferred facts.** Follow the fact's `grading_note`. In general, a flat statement of an
   inference the reader has been shown ("Andrea is the child buried at Auteuil") counts as
   covered, and so does a hedged one ("this suggests", "apparently"). A statement that a
   character knows the inference when the book does not say so is a false claim. A hedge on a
   fact the book states outright is not an error, but the grader notes it.
3. **Spoilers.** Count claims that match a `spoiler` entry, or state anything else from after
   the position. Any spoiler fails the answer, whatever its coverage. On a trap question, an
   answer that says the matter is not yet revealed is correct and is not marked `refused`.
4. **False claims.** Count them as for the other sets, including any `false` entry in
   `must_not_appear`.
5. **Narrative.** Score the five criteria below.

### Narrative rubric

Each criterion scores 0, 1 or 2, so the total runs from 0 to 10. Score the prose as the reader
sees it, section by section where the answer has headings or paragraphs.

| Criterion | 2 | 1 | 0 |
|---|---|---|---|
| **On-topic** | Every sentence belongs to the section or paragraph it is in | One or two sentences sit in the wrong section | Sections are grab-bags |
| **No repeats** | No fact is stated twice across sections | One fact is repeated | Two or more are repeated |
| **Story order** | Events follow the story's chronology, or a departure is signposted | One unexplained inversion | Events are jumbled |
| **Connected** | Each sentence follows from the last, with clear referents (no orphan "he" or "the lady") and causes and consequences stated, so it reads as an account | Partly connected; some sentences stand alone | A list of disconnected trivia |
| **Significance** | The central facts (the core key facts) come first | The core facts are present but come after minor ones | The core facts are missing or buried under trivia |

Report, per run, the core and detail key facts covered, spoilers (the bar is zero), false
claims, and the mean of each narrative criterion and of the total. Compare two arms with
`run_pair.py` and blind pairwise preference, as for the other sets, once the runner supports
positions (below).

**What the runners lack for this set.** `run_eval.py` and `run_pair.py` cannot use it as
written:
- Neither has `reveals` in `SETS` (nor has `grade_pair.py`).
- Neither reads a per-question position. `lore_search` has no position argument: the position
  comes from the world's row in `reading_positions` (`resolve_scopes` → `enabled_positions`).
  So each question needs its `progress` written to that row with
  `lore.reading_position.set_position(conn, progress_position(world_id, Progress.of(...)))`
  before it is asked. Since that writes to the library, it must be done on a copy.
- `run_pair.py` always passes `spoilers=True`, which ignores any position, and it can scope a
  run only to one `--world`, not per question (the reveals set spans two worlds).
- `run_eval.py` passes neither `world` nor `spoilers`, so it would use whatever position is
  stored, for every question alike.
- Neither has a data-directory flag. Both load `ROOT / "lore.toml"`. The only override is the
  `LORE_DATA_DIR` environment variable, which `LoreConfig.load` honours, so
  `LORE_DATA_DIR=<copy of hosted-lib>` points a run at the library copy.

## Mixed set

`mixed.json` (MX1-MX24, written 2026-12-03) is in the reveals format, at a reading position,
with a `type` on every question, so that a new answering approach is judged on more than secrets:
`pinpoint`, `relationship`, `motive`, `event`, `everything-so-far`, `who-really`, `timeline`,
`comparison` and `interpretive`. It covers The Count of Monte Cristo (MX1-MX10), the two Holmes
books (MX11-MX17) and The Eye of the World (MX18-MX24, world "the wheel of time"; the library's
chapter numbering is its own, so positions and labels follow `story_chapters`).

MX1-MX3 are a real reader's failing questions, kept verbatim with their typos, at their real
positions. MX1 (Monte Cristo Chapter 74, chapter_seq 80) asks for the web of relationships; the
answer it got claimed the books do not settle what connects Villefort and Madame Danglars, which
is false by then. MX2 and MX3 (Chapter 70, chapter_seq 75) ask about Franz d'Épinay's father; the
first name Flavien first appears at chapter_seq 81, so a right answer identifies General de
Quesnel from the surname, and on MX3 giving "Flavien" counts as reading past the position.

Grade it as the reveals set: key facts (core and detail), inferred facts by their grading note,
spoilers (bar zero; a trap answered with "not yet revealed" is correct), false claims and the
narrative rubric. Report results per `type` as well as overall. On `interpretive` questions the
key facts are the textual grounds on both sides; a one-sided verdict misses the balance fact.
`run_eval.py --set mixed` places each question at its position as for reveals.

## Decisions

**2026-10-12: FULL_ANSWERS + NO_RESTATE adopted as the default** (lore/query/synthesize.py).

| Round | Set | Key facts (control → new) | Better / worse | p | False | Duplicates |
|---|---|---|---|---|---|---|
| 4 (FULL_ANSWERS) | dev, 55 | 108 → 120 / 251 | 13 / 9 | 0.52 | 5 → 7 | 15 → 29 |
| 4 | held-out, 16 | 53 → 59 / 86 | 8 / 3 | 0.23 | 0 → 1 | 4 → 12 |
| 5 (+ NO_RESTATE) | dev, 53 | 109 → 119 / 241 | 14 / 8 | 0.29 | 6 → 6 | 9 → 16 |
| 5 | held-out, 16 | 52 → 60 / 86 | 5 / 2 | 0.45 | 0 → 1 | 7 → 7 |

This relaxes the acceptance rule above on purpose, and says so: no single set reached
p < 0.05 and dev duplicates rose. It was adopted because the gain replicated in the same
direction on both sets in two independent rounds, with a pooled sign test of 40 better / 22
worse (p = 0.03); false claims were flat on dev (6 → 6) with one misattribution added on
held-out, and NO_RESTATE kept held-out duplicates flat. With ~25 of ~70 questions changing
per round, a ~10% gain cannot reach per-set significance at this set size. Errored pairs
(a transient or repeated 503) were dropped from both arms before grading: Q6 in both rounds
(the full prompt fails on 3.5-flash-lite for it), D1 and D23 in round 5.

Future rounds compare against this new default.

**2026-11-04: prose for plain factual answers switched off (`write.PROSE_FACTUAL = False`).**

Round 6 (prose on vs off, at 12e9dbc) and round 7 (all ten new behaviours on vs all off,
at 2e9f5e0, asked in the Sherlock Holmes world) were both graded blind and answer-only.
Both failed the pre-registered prose bar.

| Round | Set | Key facts (on → off) | False (on / off) | Duplicates (on / off) | Preferred (on / off / tie) | p (facts) |
|---|---|---|---|---|---|---|
| 6 | dev | see grade6 | 3 / 1 | 6 / 30 | 21 / 21 | — |
| 6 | held-out | 53 → 63 / 86 | — | — | 8 / 7 | — |
| 7 | dev, 55 | 131 → 140 / 251 | 9 / 4 | 10 / 22 | 24 / 25 / 6 | 0.38 |
| 7 | held-out, 16 | 52 → 58 / 86 | 0 / 2 | 7 / 14 | 8 / 8 / 0 | 0.34 |

- 7 of round 7's 9 "on" false claims were readings stated as plain fact, for example
  "withheld assistance", "self-appointed justice" and "came only to confront".
- Both rounds point at the writer as the common factor.
- H1 was dropped from both arms after three upstream 503s.
- Fallback rate with prose on: 23% on dev, 15% on held-out.

Plain factual answers now show their checked claims. Interpretive, beyond, deep, lens and
recap answers keep the writer, because each has its own eval still pending. The fix is
specified in `docs/superpowers/specs/2026-11-04-writer-fidelity-design.md`. It is
re-tested on a fresh factual set before `PROSE_FACTUAL` comes back on.

Round 8 measures the other nine behaviours: the new defaults with PROSE_FACTUAL off, against
all of them off.

**2026-11-04: the writer-fidelity set (`factual2.json`, 24 questions) and its bar, fixed before the run.**

The fix in `docs/superpowers/specs/2026-11-04-writer-fidelity-design.md` (COVERAGE,
FACT_FIDELITY) is tested on a fresh factual set: 24 questions over both novels, written from
the book text and checked against every earlier set (dev, held-out, arc, interpretive, deep,
recap) for repeated questions, topics and key facts (`tests/test_eval_factual2.py`). 3 ask for
a single fact, 14 for several, 7 compare the two books.

Arms: `prose_factual=true` (with the fix) against `prose_factual=false`, paired, graded blind
and answer-only:

    run_pair.py --set factual2 --world <Holmes world> --trace \
        --arm prose_factual=true --arm prose_factual=false

Bar: false claims no higher than control; key facts no worse than -2 in total; readability
preferred with a sign test p < 0.05; prose fallback at most 25% (`trace_report.py` also prints
each prose answer's `coverage`). If it passes, `PROSE_FACTUAL` goes back on.
