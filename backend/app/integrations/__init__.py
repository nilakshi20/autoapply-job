"""Job-source integrations. One module per platform; add new ones to ADAPTERS."""
from app.integrations.adzuna import AdzunaAdapter
from app.integrations.ashby import AshbyAdapter
from app.integrations.base import (HttpClient, SourceAdapter, SourceConfigError,
                                   SourceError, SourceNotFound)
from app.integrations.greenhouse import GreenhouseAdapter
from app.integrations.lever import LeverAdapter
from app.models.enums import Platform

ADAPTERS: dict[Platform, SourceAdapter] = {
    Platform.GREENHOUSE: GreenhouseAdapter(),
    Platform.LEVER: LeverAdapter(),
    Platform.ASHBY: AshbyAdapter(),
    Platform.ADZUNA: AdzunaAdapter(),
}


def get_adapter(platform: str) -> SourceAdapter:
    try:
        return ADAPTERS[Platform(platform)]
    except (KeyError, ValueError):
        raise SourceConfigError(f"No integration for platform {platform!r}")


__all__ = ["ADAPTERS", "get_adapter", "HttpClient", "SourceError",
           "SourceNotFound", "SourceConfigError"]
