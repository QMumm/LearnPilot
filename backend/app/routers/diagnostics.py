"""Weakness diagnostics for one study space."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..schemas import DiagnosticsOut
from ..services.analytics import subject_diagnostics

router = APIRouter()


@router.get("/diagnostics", response_model=DiagnosticsOut)
def diagnostics(subject_id: str) -> dict:
    try:
        return subject_diagnostics(subject_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
