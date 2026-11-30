"""Wrong-answer notebook and scheduled review endpoints."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Query

from ..schemas import AnswerOut, ReviewAnswerIn, ReviewCardDetail, ReviewList, ApiModel
from ..services import review

router = APIRouter()


class ReviewAnswerOut(ApiModel):
    card: ReviewCardDetail
    answer: AnswerOut


@router.get("/reviews", response_model=ReviewList)
def list_reviews(
    subject_id: str | None = None,
    status: Literal["due", "active", "mastered", "all"] = "due",
    query: str = Query(default="", max_length=200),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    return review.list_reviews(subject_id=subject_id, status=status, query=query,
                               page=page, page_size=page_size)


@router.get("/reviews/{card_id}", response_model=ReviewCardDetail)
def get_review(card_id: str) -> dict:
    try:
        return review.get_review(card_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/reviews/{card_id}/answer", response_model=ReviewAnswerOut)
def answer_review(card_id: str, payload: ReviewAnswerIn) -> dict:
    try:
        return review.answer_review(card_id, payload.response, payload.expected_review_count)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except review.ReviewConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
