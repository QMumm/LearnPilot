"""Remove throwaway rows from the demo database and report the remaining state.

The screenshot/audit pass creates an in-progress attempt so the exam player has
something to render.  This script deletes only attempts that are still
in progress (never a graded one), together with their answers and error tags,
then prints a short inventory so the demo data can be sanity-checked.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "backend" / "data" / "learnpilot.db"


def main(argv: list[str]) -> int:
    keep = "--keep-open" in argv
    if not DB.exists():
        print(f"demo database not found: {DB}")
        return 1

    con = sqlite3.connect(DB)
    con.execute("PRAGMA foreign_keys = ON")
    cur = con.cursor()
    try:
        open_attempts = [
            row[0]
            for row in cur.execute(
                "select id from exam_attempts where status != 'graded'"
            ).fetchall()
        ]
        if open_attempts and not keep:
            marks = ",".join("?" * len(open_attempts))
            cur.execute(
                f"delete from review_cards where source_attempt_id in ({marks})",
                open_attempts,
            )
            cur.execute(
                f"delete from error_tags where answer_id in "
                f"(select id from answers where attempt_id in ({marks}))",
                open_attempts,
            )
            cur.execute(f"delete from answers where attempt_id in ({marks})", open_attempts)
            cur.execute(f"delete from exam_attempts where id in ({marks})", open_attempts)
            cur.execute(
                f"delete from jobs where kind = 'grade_attempt' and ref_id in ({marks})",
                open_attempts,
            )
            con.commit()
            print(f"removed {len(open_attempts)} in-progress attempt(s)")
        elif open_attempts:
            print(f"kept {len(open_attempts)} in-progress attempt(s) (--keep-open)")

        inventory = {
            "materials": "select count(*) from materials",
            "knowledge_points": "select count(*) from knowledge_points",
            "exams": "select count(*) from exams",
            "questions": "select count(*) from questions",
            "graded_attempts": "select count(*) from exam_attempts where status = 'graded'",
            "answers": "select count(*) from answers",
            "review_cards": "select count(*) from review_cards",
            "review_events": "select count(*) from review_events",
            "training_sessions": "select count(*) from training_sessions",
        }
        for label, sql in inventory.items():
            print(f"{label}: {cur.execute(sql).fetchone()[0]}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
