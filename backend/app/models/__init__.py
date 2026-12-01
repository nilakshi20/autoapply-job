# Import every model here so Base.metadata knows about it (needed by Alembic).
from app.models.user import User
from app.models.profile import Profile
from app.models.resume import Resume
from app.models.company import Company, JobSource
from app.models.job_identity import JobIdentity
from app.models.job import Job
from app.models.application import Application, ApplicationEvent
from app.models.run import PipelineRun
from app.models.matching import JobEmbedding, JobLabel, JobMatch, MLModel

__all__ = [
    "User", "Profile", "Resume", "Company", "JobSource", "JobIdentity",
    "Job", "Application", "ApplicationEvent", "PipelineRun",
    "JobEmbedding", "JobMatch", "JobLabel", "MLModel",
]
