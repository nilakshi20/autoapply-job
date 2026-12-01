"""Admin commands. Run from backend/:

    python -m app.cli create-user you@example.com
    python -m app.cli add-company "Acme" --careers-url https://jobs.lever.co/acme
    python -m app.cli add-company "Acme" --platform greenhouse --identifier acme
    python -m app.cli add-adzuna                 # searches your profile's roles x locations
    python -m app.cli sources
    python -m app.cli sync                       # all enabled sources
    python -m app.cli sync --source-id 3
    python -m app.cli upload-resume path/to/resume.pdf
    python -m app.cli match                      # score jobs
    python -m app.cli top -n 20 --why
    python -m app.cli label 123 yes              # training data
    python -m app.cli train
"""
import argparse
import getpass
import logging
import sys

from sqlalchemy import select

from app.database.session import SessionLocal
from app.integrations import HttpClient
from app.integrations.detect import detect
from app.models import User
from app.services import company_service as cs
from app.services.sync_service import enabled_sources, sync_source
from app.services.user_service import create_user, get_user_by_email


def _user(db, email: str | None) -> User:
    if email:
        user = get_user_by_email(db, email)
        if not user:
            raise SystemExit(f"No user {email}")
        return user
    users = list(db.scalars(select(User).limit(2)))
    if len(users) != 1:
        raise SystemExit("Pass --email (there isn't exactly one user)" if users
                         else "No users yet: run create-user first")
    return users[0]


def _create_user(args) -> int:
    if args.password_stdin:
        password = sys.stdin.readline().rstrip("\n")
    else:
        password = getpass.getpass("Password (min 12 chars): ")
        if password != getpass.getpass("Repeat password: "):
            print("Passwords don't match.", file=sys.stderr)
            return 1
    with SessionLocal() as db:
        try:
            user = create_user(db, args.email, password)
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        db.commit()
        print(f"Created user #{user.id} ({user.email}) with default profile.")
    return 0


def _add_company(args) -> int:
    with SessionLocal() as db, HttpClient() as http:
        user = _user(db, args.email)
        try:
            company = cs.create_company(db, user.id, name=args.name, careers_url=args.careers_url)
            if args.platform:
                found = [(args.platform, args.identifier, {})]
            elif args.careers_url:
                found = [(d.platform, d.identifier, d.config) for d in detect(http, args.careers_url)]
            else:
                found = []
            for platform, identifier, config in found[:1]:
                s = cs.add_source(db, user.id, company_id=company.id, platform=platform,
                                  identifier=identifier, config=config)
                print(f"Source #{s.id}: {platform} '{identifier}'")
            if not found:
                print("No ATS board detected; company saved without a source.")
        except (ValueError, cs.Conflict) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        db.commit()
        print(f"Company #{company.id} '{company.name}' saved.")
    return 0


def _add_adzuna(args) -> int:
    with SessionLocal() as db:
        user = _user(db, args.email)
        config = {k: v for k, v in {"what": args.what, "where": args.where,
                                    "country": args.country}.items() if v}
        try:
            s = cs.add_source(db, user.id, platform="adzuna", identifier=args.name, config=config)
        except (ValueError, cs.Conflict) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        db.commit()
        print(f"Adzuna source #{s.id} '{s.identifier}' saved: {s.config}")
    return 0


def _sources(args) -> int:
    with SessionLocal() as db:
        user = _user(db, args.email)
        for s in cs.list_sources(db, user.id):
            company = s.company.name if s.company else "-"
            state = "on " if s.enabled else "off"
            print(f"#{s.id:<4} {state} {s.platform:<11} {s.identifier:<25} {company:<20} "
                  f"last ok: {s.last_success_at or 'never'}"
                  + (f"  ERROR: {s.last_error}" if s.last_error else ""))
    return 0


def _sync(args) -> int:
    logging.basicConfig(level=logging.WARNING)
    with SessionLocal() as db, HttpClient() as http:
        user = _user(db, args.email)
        sources = [cs.get_source(db, user.id, args.source_id)] if args.source_id \
            else enabled_sources(db, user.id)
        failed = 0
        for s in sources:
            r = sync_source(db, s, http)
            if r.ok:
                print(f"OK   {r.platform}/{r.identifier}: {r.fetched} fetched, {r.created} new "
                      f"({r.duplicates} duplicates), {r.updated} updated, {r.closed} closed, "
                      f"{r.already_applied} already applied, {r.skipped} skipped [{r.seconds}s]")
            else:
                failed += 1
                print(f"FAIL {r.platform}/{r.identifier}: {r.error}")
        print(f"{len(sources) - failed}/{len(sources)} sources synced.")
    return 1 if failed and failed == len(sources) else 0


def _upload_resume(args) -> int:
    from pathlib import Path

    from app.ml.resume_parser import InvalidResume
    from app.services.resume_service import upload_resume
    path = Path(args.path)
    with SessionLocal() as db:
        user = _user(db, args.email)
        try:
            r = upload_resume(db, user.id, path.name, path.read_bytes(), label=args.label)
        except (InvalidResume, OSError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        db.commit()
        print(f"Resume #{r.id} '{r.label}' stored privately (default).")
        print(f"Skills found ({len(r.parsed_skills)}): {', '.join(r.parsed_skills) or '-'}")
        print(f"Experience estimate from dates: {r.parsed_experience_years or 'not found'} years")
        if r.parse_warning:
            print(f"WARNING: {r.parse_warning}")
    return 0


def _match(args) -> int:
    from app.services.matching_service import MatchingError, match_jobs
    with SessionLocal() as db:
        user = _user(db, args.email)
        try:
            s = match_jobs(db, user.id, force=args.force)
        except MatchingError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        print(f"Scored {s.scored} jobs ({s.unchanged} already up to date). {s.by_category}")
        print("Model: " + (f"trained v{s.model_version}" if s.model_version else "rules only"))
    return 0


def _top(args) -> int:
    from app.models import Job, JobMatch
    with SessionLocal() as db:
        user = _user(db, args.email)
        rows = db.execute(select(JobMatch, Job).join(Job, Job.id == JobMatch.job_id)
                          .where(JobMatch.user_id == user.id, Job.status != "closed")
                          .order_by(JobMatch.score.desc()).limit(args.n)).all()
        for m, j in rows:
            print(f"job #{j.id:<6} {float(m.score):5.1f} {m.category:<12} {j.company_name[:18]:<18} "
                  f"{j.title[:50]:<50} {(j.location or '')[:25]}")
            if args.why:
                print("        " + " | ".join(m.reasons))
                if m.missing_skills:
                    print(f"        missing: {', '.join(m.missing_skills)}")
    return 0


def _label(args) -> int:
    from app.services.matching_service import MatchingError, label_counts, label_job
    with SessionLocal() as db:
        user = _user(db, args.email)
        try:
            label_job(db, user.id, args.job_id, args.verdict == "yes")
        except MatchingError as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1
        db.commit()
        print(f"Labelled. Totals: {label_counts(db, user.id)}")
    return 0


def _train(args) -> int:
    from app.ml.classifier import NotEnoughLabels
    from app.services.matching_service import train_model
    with SessionLocal() as db:
        user = _user(db, args.email)
        try:
            out = train_model(db, user.id, activate=True if args.activate else None)
        except NotEnoughLabels as e:
            print(f"Not trained: {e}", file=sys.stderr)
            return 1
        print(out.message)
        for name, m in (("model (cross-validated)", out.model.metrics["cross_validation"]),
                        ("rules baseline", out.model.metrics["rules_baseline"])):
            print(f"  {name:<24} " + "  ".join(f"{k}={v}" for k, v in m.items()))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("create-user", help="Create a login user and seed their profile")
    p.add_argument("email")
    p.add_argument("--password-stdin", action="store_true",
                   help="Read the password from stdin instead of prompting")
    p.set_defaults(func=_create_user)

    p = sub.add_parser("add-company", help="Add a target company (auto-detects its ATS)")
    p.add_argument("name")
    p.add_argument("--careers-url")
    p.add_argument("--platform", choices=["greenhouse", "lever", "ashby"])
    p.add_argument("--identifier", help="Board token / slug (with --platform)")
    p.add_argument("--email")
    p.set_defaults(func=_add_company)

    p = sub.add_parser("add-adzuna", help="Add an Adzuna search source")
    p.add_argument("--name", default="profile-search")
    p.add_argument("--what", help="Search text (default: your profile's target roles)")
    p.add_argument("--where", help="Location (default: your profile's locations)")
    p.add_argument("--country", default="in")
    p.add_argument("--email")
    p.set_defaults(func=_add_adzuna)

    p = sub.add_parser("sources", help="List job sources and their sync status")
    p.add_argument("--email")
    p.set_defaults(func=_sources)

    p = sub.add_parser("sync", help="Fetch jobs from sources now")
    p.add_argument("--source-id", type=int)
    p.add_argument("--email")
    p.set_defaults(func=_sync)

    p = sub.add_parser("upload-resume", help="Upload your resume (PDF/DOCX) and parse it")
    p.add_argument("path")
    p.add_argument("--label")
    p.add_argument("--email")
    p.set_defaults(func=_upload_resume)

    p = sub.add_parser("match", help="Score jobs against your profile and resume")
    p.add_argument("--force", action="store_true", help="Rescore everything")
    p.add_argument("--email")
    p.set_defaults(func=_match)

    p = sub.add_parser("top", help="Show the best-matching open jobs")
    p.add_argument("-n", type=int, default=20)
    p.add_argument("--why", action="store_true", help="Show reasons and missing skills")
    p.add_argument("--email")
    p.set_defaults(func=_top)

    p = sub.add_parser("label", help="Mark a job relevant or not (training data)")
    p.add_argument("job_id", type=int)
    p.add_argument("verdict", choices=["yes", "no"])
    p.add_argument("--email")
    p.set_defaults(func=_label)

    p = sub.add_parser("train", help="Train + evaluate the relevance model on your labels")
    p.add_argument("--activate", action="store_true",
                   help="Use the new model even if it doesn't beat the rules")
    p.add_argument("--email")
    p.set_defaults(func=_train)

    args = parser.parse_args(argv)
    if args.command == "add-company" and bool(args.platform) != bool(args.identifier):
        parser.error("--platform and --identifier go together")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
