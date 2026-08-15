from __future__ import annotations

from fastapi import APIRouter, Depends

from app.config import Settings, get_settings

router = APIRouter(tags=["health"])


@router.get("/health")
def health(settings: Settings = Depends(get_settings)) -> dict:
    return {
        "status": "ok",
        "groq_narration_enabled": settings.groq_enabled,
        "healthy_threshold_days": settings.healthy_threshold_days,
        "workflow_threshold_days": settings.workflow_threshold_days,
    }
