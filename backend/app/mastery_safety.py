"""Serialize shared learning samples across exams, training, and reviews."""

from sqlalchemy import update

from .job_context import fence_write
from .models import Mastery, Subject


def lock_learning_subject(session, subject_id: str) -> None:
    """Take locks in job -> subject -> business resource order.

    Locking the persistent subject row also covers first-sample creation, when
    no Mastery row exists yet. A fresh transaction acquires it again. SQLite's
    conditional write starts its write transaction; PostgreSQL locks the row.
    """
    fence_write(session)
    transaction = session.get_transaction()
    previous = session.info.get("learning_subject_locks")
    if previous is not None and previous[0] is transaction and subject_id in previous[1]:
        return
    result = session.execute(update(Subject).where(Subject.id == subject_id)
                             .values(name=Subject.name, updated_at=Subject.updated_at)
                             .execution_options(synchronize_session=False))
    if result.rowcount != 1:
        raise ValueError("学习空间不存在")
    if previous is None or previous[0] is not session.get_transaction():
        locked = set()
    else:
        locked = previous[1]
    locked.add(subject_id)
    session.info["learning_subject_locks"] = (session.get_transaction(), locked)
    # Business callers may have read mastery while the network was pending.
    # Expire only these shared aggregates; preserve their pending answer edits.
    for value in list(session.identity_map.values()):
        if isinstance(value, Mastery) and value.subject_id == subject_id:
            session.expire(value)
