# 01 · Repo foundation

**What was built:** the skeleton every later milestone plugs into: a Python project managed by `uv`, a FastAPI app with
health endpoints, typed settings from environment variables, lint/format/type checks, a test runner, a disposable local
database, and CI that runs all of it on every push.

## Files to read (in this order)
| File | What it does |
|---|---|
| `pyproject.toml` | Dependencies, and config for pytest, ruff and mypy in one place |
| `app/settings.py` | Every setting the app reads, with types and safe defaults |
| `app/main.py` | `create_app()` factory with `/healthz` and `/readyz` |
| `tests/test_health.py` | Calls the app in-process, no server needed |
| `Makefile` | `make dev`, `make run`, `make lint`, `make test`, `make db-up` |
| `compose.yaml` | Throwaway Postgres + pgvector for offline tests |
| `.github/workflows/ci.yml` | Same lint and tests on GitHub, with a Postgres service container |
| `.env.example` | What you put in `.env` (Supabase URLs, model tiers, Langfuse keys) |

## Concepts

**1. `uv` and the lockfile.** `uv sync` installs exactly the versions in `uv.lock`, so your laptop, this cloud session and
CI run identical dependencies. `uv sync --locked` in CI fails if `pyproject.toml` and the lockfile disagree, which catches
"I added a dependency but forgot to lock it".

**2. Settings as a typed object.** `pydantic-settings` reads environment variables into a class with types. A typo in a
number fails at startup instead of mid-incident. Secrets use `SecretStr`, so they print as `**********` in logs and
tracebacks. `get_settings()` is cached so the environment is read once.

**3. Liveness vs readiness.** `/healthz` answers "is the process alive?" (restart it if not). `/readyz` answers "can it
serve traffic?" (stop sending requests if not, but don't restart). Later milestones make `/readyz` check Postgres and the
MCP servers. Mixing the two up causes restart loops when a dependency is down.

**4. Why two databases.** Supabase is the real database (the demo and your data). Tests use a disposable local Postgres
with the same migrations, so tests can wipe tables freely, run offline, and never touch real data. CI gets its own via a
GitHub Actions service container.

**5. App factory.** `create_app()` builds a fresh app each call, so tests get an isolated instance and can override
settings without global state leaking between tests.

## Try it
```bash
make dev
```
```bash
make lint test
```
```bash
make run
```
Then open http://localhost:8000/docs for the auto-generated API docs.

**Predict, then change:** set `APP_MODE=staging` in `.env` and run `make run`. Predict what happens before you try.
(Answer: startup fails with a validation error, because `app_mode` only allows `lab` or `prod`. That is the point of typed
settings.)

## Interview questions you should be able to answer
1. **Why `uv` instead of pip + requirements.txt?** Fast resolver, a real lockfile with hashes, one tool for Python
   versions, virtualenvs and running commands; `--locked` makes CI fail on drift.
2. **What's the difference between your health and readiness endpoints?** Liveness restarts a stuck process; readiness
   takes an instance out of rotation while a dependency is down. Using readiness for DB checks avoids restart storms.
3. **How do you keep secrets out of logs and the repo?** `.env` is git-ignored, `.env.example` documents the keys, and
   secrets are `SecretStr`, which masks them when printed.
4. **Why don't your tests run against Supabase?** Tests must be repeatable, fast and destructive-safe. A disposable
   Postgres with identical migrations gives that; Supabase is only for the running app.
5. **What does strict mypy buy you in an agent project?** Agents pass many structured objects between steps (alerts,
   evidence, proposals). Static types catch mismatched shapes before runtime, which matters more when a model produces
   some of those objects.
