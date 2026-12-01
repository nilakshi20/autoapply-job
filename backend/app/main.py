from fastapi import FastAPI

from app.api.auth import router as auth_router
from app.api.companies import router as companies_router
from app.api.health import router as health_router
from app.api.matching import router as matching_router
from app.api.profile import router as profile_router
from app.api.resumes import router as resumes_router
from app.config.settings import settings

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION
)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(companies_router)
app.include_router(profile_router)
app.include_router(resumes_router)
app.include_router(matching_router)


@app.get("/")
def root():
    return {
        "message": "AutoApply AI Backend Running"
    }
