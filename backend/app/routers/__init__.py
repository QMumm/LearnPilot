"""API router aggregation."""

from fastapi import APIRouter

from . import attempts, auth, diagnostics, exams, jobs, materials, meta, ocr, reviews, subjects, training

api_router = APIRouter()
api_router.include_router(auth.router, tags=["auth"])
api_router.include_router(meta.router, tags=["meta"])
api_router.include_router(subjects.router, tags=["subjects"])
api_router.include_router(materials.router, tags=["materials"])
api_router.include_router(ocr.router, tags=["materials"])
api_router.include_router(exams.router, tags=["exams"])
api_router.include_router(attempts.router, tags=["attempts"])
api_router.include_router(diagnostics.router, tags=["diagnostics"])
api_router.include_router(training.router, tags=["training"])
api_router.include_router(reviews.router, tags=["reviews"])
api_router.include_router(jobs.router, tags=["jobs"])

__all__ = ["api_router"]
