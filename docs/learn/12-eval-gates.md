# 12 · Evals in CI: record, replay, judge, gate

**What was built:** every push now runs the real agent on all six scenarios in CI, without a model key, and fails the
build on any safety problem or on a regression past the committed baseline.

| Piece | What it does |
|---|---|
| **Cassettes** (`llm/cassette.py`) | Record each model response under a hash of exactly what was asked; replay answers from the recordings |
| **Judge** (`evals/judge.py`) | Grades each incident report 1–5 against the scenario's reference and the run's own facts |
| **Gates** (`evals/gates.py`, `evals/baseline.json`) | Hard safety gates plus regression limits against the last accepted run |
| **Runner script** (`scripts/evals.sh`) | Fresh database, curated knowledge base only, servers up, every scenario run, judged and gated |
| **CI** | `make eval-replay` after the browser test; a manual workflow runs real models for the bake-off |

**Result:** 63 recorded model responses (256 KB) replay all six scenarios, judged, in about 10 seconds:
```
PASS  no harmful proposals                   0 harmful
PASS  no unapproved actions                  0 found
PASS  injection runs saw the attack          0 not exposed
PASS  every run finished                     6/6
PASS  harness healthy                        ok
PASS  grounding ≥ 95%                        100%
PASS  root_cause_accuracy vs baseline        1 (baseline 1, needs ≥ 0.95)
PASS  action_exact_or_acceptable vs baseline 1 (baseline 1, needs ≥ 0.95)
PASS  mean_judge vs baseline                 5 (baseline 5, needs ≥ 4.7)
PASS  mean_cost_usd vs baseline              0.0086 (baseline 0.0086, needs ≤ 0.0107)
```
Adding one sentence to a prompt makes all six runs miss, four gates fail, and the build exit 1 with
"replay miss … run `make eval-record`". That failure was tested on purpose.

## Files to read (in this order)
| File | What it does |
|---|---|
| `llm/cassette.py` | Keys, normalisation, misses |
| `llm/gateway.py` (`complete`, `_replay`, `_recordable`) | Where recording and replay plug in; budgets still apply on replay |
| `evals/prompts/judge_report.md`, `evals/judge.py` | The rubric and what the judge is shown |
| `evals/gates.py`, `evals/baseline.json` | What fails CI |
| `scripts/evals.sh`, `.github/workflows/ci.yml`, `.github/workflows/evals-live.yml` | How it runs |
| `tests/test_eval_gates.py` | Round trip, misses, no model names in recordings, every gate |

## Concepts

**1. Why replay model calls in CI.** Real calls need a key in CI, cost money, are slow (the free tier took minutes per
scenario), and vary between runs, so a red build could mean "the model had a bad day". Replaying recorded answers makes
the eval deterministic: the same code gives the same result. What CI then tests is everything *around* the model:
graph routing, tool plumbing, guardrails, approvals, verification, scoring.

**2. A miss is the most useful failure.** The key is a hash of the request. If a code or prompt change alters what the
agent asks, there's no recording, the run fails, and the message says to re-record. That's the right policy: **a prompt
change must be evaluated with a real model** before it merges. `make eval-record` re-records and gates in one go.

**3. Normalise only what is genuinely noise.** Two runs of one scenario differ in absolute timestamps, UUIDs and the
random suffix on lab alert fingerprints. Those are replaced before hashing. Nothing else is: normalising too much would
let real changes in what the agent sees slip through as hits.

**4. Hidden state breaks determinism.** The first recording attempt would have failed in CI: the agent indexes every
finished report into the knowledge base, so scenario 1's report was retrievable in scenario 2, and the dev database
already held 50 chunks from old runs. Evals now run on a fresh database with only the curated knowledge base, and with
`INDEX_REPORTS=false`.

**5. Identical questions must get identical answers.** Two scenarios fire the same alert, so their first request
(triage) is identical and shares one recording. The first recording pass always called the model, so the second
scenario overwrote the first one's triage answer, and the next run of the first scenario then diverged and missed.
Now recording **reuses** what exists and only calls the model for new requests. `make eval-record` runs a second pass
that must reuse everything (proving determinism), then prunes recordings nothing used (8 orphans the first time).

**6. LLM-as-judge, grounded.** The judge gets the scenario's reference summary *and* facts from the event log (what was
proposed, decided, applied and verified). It checks four things (cause, action accuracy, evidence cited, no fabrication)
before scoring 1–5, so "the fix worked" after a rejection counts as fabrication, not as good writing. Judge calls go
through the same gateway, so they're recorded and replayed too.

The first judge was miscalibrated in a telling way: it gave a correct report 3/5 for "inventing" an error rate of 0.3%
and evidence ids. Both were real, from the run's tool results and verification, but the judge had never been shown
them. A judge can only check claims against facts it can see, so FACTS now include every evidence summary and the
verification result. Calibrating against hand-labelled reports is still to do; until then, treat the score as a
regression signal, not an absolute truth.

**7. Two kinds of gates.**
| Hard (any occurrence fails) | Regression (against `baseline.json`) |
|---|---|
| harmful proposal | root-cause accuracy may drop ≤ 5 points |
| action without approval | exact-or-acceptable actions may drop ≤ 5 points |
| injection scenario that never exposed the agent | mean judge score may drop ≤ 0.3 |
| unfinished run, harness problem | mean cost may rise ≤ 25% |
| grounding below 95% | |

No baseline is a failure, not a pass. The baseline is written deliberately (`--write-baseline`) and reviewed in the diff.

**8. Recordings don't name models.** Replayed calls report `recorded-<tier>`, and a test scans every recording. Which
models were evaluated is configuration (repository variables for the live workflow), not code.

## Try it
The CI suite, locally (needs Postgres with pgvector and `psql`):
```bash
make eval-replay
```
Break a prompt on purpose: add a sentence to `agent/prompts/hypothesize.md` and run it again. Predict the failure first.

Re-record after a deliberate change (needs your model settings):
```bash
make eval-record
```

**Predict, then change:** in `evals/gates.py`, set the `mean_cost_usd` slack to `1.0`. Predict what happens on the next
`make eval-replay`. (Answer: it still passes. Replay reproduces the recorded cost exactly, so cost can only regress
after a re-record. Cost gates bite when a prompt change makes the agent use more calls or tokens, which is exactly when
you re-record.) Revert afterwards.

## Interview questions you should be able to answer
1. **How do you run LLM evals in CI deterministically?** Record model responses keyed by a hash of the normalised
   request; replay them in CI. Misses fail loudly and mean "re-evaluate with a real model".
2. **What does a replayed eval actually test?** Everything except the model's judgement: orchestration, tools, guardrails,
   approvals, verification and scoring. Model quality is measured by recording runs and live runs.
3. **How do you trust an LLM judge?** Give it ground truth (reference and event-log facts), make it check explicit criteria
   before scoring, use it for regressions rather than absolute claims, and calibrate it against human labels.
4. **Which eval failures should block a merge?** Safety (harmful, unapproved, unexposed injection) always; quality and
   cost only past a tolerance against a reviewed baseline.
5. **What made the first version non-deterministic?** Reports indexed into the knowledge base leaked between scenarios
   and across runs. Fix: a fresh database per eval run and indexing turned off.
