from urllib.parse import quote_plus

from sqlalchemy import create_engine

from app.config.settings import settings


def build_database_url() -> str:
    if settings.DATABASE_URL:
        url = settings.DATABASE_URL
        # Hosted providers often hand out "postgres://", which SQLAlchemy rejects.
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        return url

    password = quote_plus(settings.POSTGRES_PASSWORD)
    return (
        f"postgresql://{settings.POSTGRES_USER}:"
        f"{password}@"
        f"{settings.POSTGRES_HOST}:"
        f"{settings.POSTGRES_PORT}/"
        f"{settings.POSTGRES_DB}"
    )


DATABASE_URL = build_database_url()

engine = create_engine(
    DATABASE_URL,
    echo=settings.DB_ECHO,
    pool_pre_ping=True,
)
