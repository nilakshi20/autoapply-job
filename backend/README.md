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
