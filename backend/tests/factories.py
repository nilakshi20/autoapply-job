import itertools

from app.models.enums import Platform
from app.services.job_service import JobPosting, ingest_job

_ids = itertools.count(1)

DESC = (
    "We are looking for a Python developer with 2-3 years of experience building "
    "REST APIs with FastAPI and SQLAlchemy on PostgreSQL. You will design backend "
    "services, integrate LLM features using LangChain and retrieval augmented "
    "generation, write tests, deploy with Docker on AWS, and collaborate with the "
    "product team in our Noida office. Experience with Redis and vector databases "
    "such as FAISS is a plus. Strong fundamentals in data structures are required."
)


def posting(source=Platform.GREENHOUSE, *, title="Python Developer", company="ABC Company",
            location="Noida", url=None, description=DESC, source_job_id=None) -> JobPosting:
    n = next(_ids)
    return JobPosting(
        source=source, source_job_id=source_job_id or f"{source}-{n}",
        title=title, company_name=company, location=location,
        job_url=url or f"https://{source}.example.com/jobs/{n}", description=description,
    )


def ingest(db, user, **kw):
    result = ingest_job(db, user.id, posting(**kw))
    db.commit()
    return result
