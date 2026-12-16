"""Process-local wake-ups. Only the database can authorize actual execution."""

from collections import OrderedDict, deque
from queue import Queue
from time import monotonic

from ..constants import JOB_KIND_GRADE_ATTEMPT

Entry = str | tuple[str, str]


class FairJobQueue(Queue[Entry]):
    """Rotate accounts within each lane, offering ordinary work every fourth turn."""

    def _init(self, maxsize: int) -> None:
        self.queue: OrderedDict[Entry, float] = OrderedDict()
        self._grading: OrderedDict[str, deque[Entry]] = OrderedDict()
        self._ordinary: OrderedDict[str, deque[Entry]] = OrderedDict()
        self._grade_streak = 0
        self._pending_grades = 0

    def put(self, item: Entry, block=True, timeout=None, *, kind: str = "") -> None:
        # Unbounded notification queue. Count only distinct pending jobs in join().
        with self.not_empty:
            if item in self.queue:
                return
            namespace = item[0] if isinstance(item, tuple) else "local"
            grading = kind == JOB_KIND_GRADE_ATTEMPT
            lane = self._grading if grading else self._ordinary
            lane.setdefault(namespace, deque()).append(item)
            self._pending_grades += int(grading)
            self.queue[item] = monotonic()
            self.unfinished_tasks += 1
            self.not_empty.notify()

    def _get(self) -> Entry:
        # Queue.get holds the mutex, including for multiple worker threads.
        if self._grading and (not self._ordinary or self._grade_streak < 3):
            lane = self._grading
            self._grade_streak = self._grade_streak + 1 if self._ordinary else 0
            self._pending_grades -= 1
        else:
            lane = self._ordinary
            self._grade_streak = 0
        namespace, jobs = lane.popitem(last=False)
        item = jobs.popleft()
        if jobs:
            lane[namespace] = jobs
        del self.queue[item]
        return item

    def snapshot(self) -> dict[str, int]:
        with self.mutex:
            oldest = next(iter(self.queue.values()), None)
            age = max(0, int(monotonic() - oldest)) if oldest is not None else 0
            return {"pending_notifications": len(self.queue), "pending_grades": self._pending_grades,
                    "oldest_notification_sec": age}
