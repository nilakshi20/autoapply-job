# AutoApply AI – Backend

FastAPI + PostgreSQL backend for the AI job-application agent.

## Setup

```bash
cd backend
pip install -r requirements.txt
cp .env.example .env          # then fill it in (JWT_SECRET_KEY: see the comment in the file)
python -m alembic upgrade head
python -m app.cli create-user you@example.com   # prompts for a password (min 12 chars)
uvicorn app.main:app --reload
```

Creating a user also creates their profile from `seed/default_profile.json`
(roles, skills, location, experience, CTC, daily target). After that the profile
lives in the database and is edited from the dashboard. The JSON is only the
starting point.

There is no public sign-up endpoint (single-user setup). Log in at
`POST /auth/login` (form fields `username`, `password`) to get a bearer token.

## Tests

```bash
python -m pytest
```

Tests use a separate database, `<POSTGRES_DB>_test`. It is created automatically,
built with the real migrations, and emptied after every test. Your real data is
never touched.

## Job sources

| Source | How | Key needed |
|---|---|---|
| Greenhouse | Public Job Board API, full board per company | No |
| Lever | Public Postings API (paged; `{"region": "eu"}` for EU accounts) | No |
| Ashby | Public Job Posting API, incl. salary where published | No |
| Adzuna | Search API; queries = your profile's roles × locations unless you set `what`/`where` | Free key: `ADZUNA_APP_ID`, `ADZUNA_APP_KEY` |

LinkedIn, Naukri and Indeed have no authorized job API, so they aren't sources.
Record applications you make there with "mark applied" instead.

```bash
python -m app.cli add-company "Acme" --careers-url https://acme.com/careers   # detects the ATS
python -m app.cli add-company "Acme" --platform lever --identifier acme       # or say it explicitly
python -m app.cli add-adzuna
python -m app.cli sources        # health of each source
python -m app.cli sync           # fetch now
```

The same operations are available over the API: `/companies`, `/sources`,
`/sources/detect`, `/sources/{id}/sync`.

A failing source is recorded (`last_error`, `consecutive_failures`) and the
others continue. Postings that disappear from a company's board are marked
`closed`, and reopen if they come back. Adzuna listings must be shown with an
"Adzuna" label linked to Adzuna (their terms); the dashboard will do that.

## Matching (resume + AI/ML scoring)

```bash
python -m app.cli upload-resume path/to/resume.pdf   # PDF or DOCX, stored privately
python -m app.cli match                              # score open jobs
python -m app.cli top -n 20 --why                    # best matches with reasons
python -m app.cli label 123 yes                      # teach it: relevant / not
python -m app.cli train                              # after ~30+ labels (200 is better)
```

Each job gets a 0-100 score from five explainable parts:

| Part | Weight | How |
|---|---|---|
| Role | 30% | Job title vs your target roles: sentence embeddings (all-MiniLM-L6-v2), fuzzy text, and role keywords (python, back end, AI, ML...) on engineering titles |
| Semantic | 25% | Job description vs your resume + skills (embeddings) |
| Skills | 25% | Share of the job's skills you have (from profile + resume); needs 5+ listed skills for a full score |
| Experience | 10% | Job's years vs your range, or Senior/Lead/Staff in the title |
| Location | 10% | Your cities (Delhi NCR covers Noida/Gurugram/...), remote only if India-based |

Categories: Excellent 75+, Good 60+, Moderate 45+, else Not Relevant. Hard limits
force Not Relevant whatever the score: wrong location, non-engineering job function
(sales, product, recruiting...), a clearly different role, or 5+ years over your range.
A listed salary below your minimum CTC costs 10 points.

**Trained model:** label jobs and run `train`. A logistic-regression classifier is
trained on your labels and evaluated by cross-validation against the plain rule
score. It is switched on only if it does better (or with `--activate`). It then
adjusts scores 50/50 with the rules but can never lift a hard-limited job. No model
exists until you've trained one.

Embeddings are cached per job, so a daily run only embeds new or changed postings.
Jobs ruled out by location aren't embedded at all. The model (~90 MB) downloads
once into `storage/model_cache/`.

## How duplicate prevention works

| Layer | What it does | Where |
|---|---|---|
| Normalization | "ABC Company Pvt. Ltd." = "abc company"; "Sr. Python Dev – Noida" = "senior python engineer"; Gurgaon = Gurugram | `app/utils/normalize.py` |
| Job identity | Every posting links to one canonical *identity* (company + title + location). The same opening on LinkedIn, Naukri and Indeed = 1 identity | `job_identities` table, `dedup_service.resolve_identity` |
| Matching order | exact identity → same canonical URL → fuzzy (company/title similarity, seniority, location, description similarity) | `dedup_service` |
| Database constraint | `UNIQUE (user_id, job_identity_id)` on `applications`: a second application for the same opening can't be stored | migration `c380d50dfc3d` |
| Concurrency | Per-user advisory lock + compare-and-set status updates; submission needs a claim (`submitting` + unique idempotency key) | `application_service` |
| Unknown outcomes | If a submission's result is unknown (crash/timeout), it stays `submitting` and blocks retries until you check it | `record_submission_result` |
| Manual updates | `mark_applied_manually()` records applications you made yourself, with or without a discovered job | `application_service` |

Bias: when unsure, it treats the posting as a duplicate and **skips** it.
The thresholds are in `app/utils/constants.py`.

## Layout

```
app/
  api/          auth (login, me), health; more routes in Phase F
  core/         password hashing, JWT
  models/       SQLAlchemy models + enums (status values)
  services/     dedup, job ingest, application lifecycle, users
  utils/        normalization, text similarity, thresholds
  cli.py        admin commands (create-user)
alembic/        migrations
seed/           initial profile values
tests/
```
