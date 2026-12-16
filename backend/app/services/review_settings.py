"""Review intervals apply to future answers; existing due times stay stable."""
from ..db import db_session
from ..models import AppSetting
from ..schemas import ReviewSchedule

KEY = 'review_schedule'


def load_review_schedule(session=None) -> ReviewSchedule:
    if session is None:
        with db_session() as owned:
            return load_review_schedule(owned)
    row = session.get(AppSetting, KEY)
    return ReviewSchedule.model_validate(row.value_json if row else {})


def save_review_schedule(schedule: ReviewSchedule) -> ReviewSchedule:
    with db_session() as session:
        row = session.get(AppSetting, KEY)
        if row is None:
            row = AppSetting(key=KEY)
        row.value_json = schedule.model_dump()
        session.add(row)
    return schedule
