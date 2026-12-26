"""Deadline reminders at 30, 14, 7, 3 and 1 day.

- Each reminder goes out once.
- If the laptop was off, only the most recent missed reminder is sent.
- If the date changes, reminders start again for the new date.
- Reminders stop when the work is submitted or ticked as done.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .notify import Notifier
from .store import Store

DAYS = (30, 14, 7, 3, 1)


def due_reminders(store: Store, now: datetime) -> list[tuple[dict, int, list[int]]]:
    """Each item: the deadline, days left, and the reminder steps this email covers."""
    out = []
    for d in store.deadlines(open_only=True):
        due = datetime.fromisoformat(d["due"])
        left = (due.date() - now.astimezone(due.tzinfo).date()).days
        if due <= now:
            continue
        passed = [n for n in DAYS if left <= n]
        fresh = set(passed) - store.reminded(d["key"], d["due"])
        if passed and min(passed) in fresh:
            out.append((d, left, passed))
    return out


def send_reminders(store: Store, notifier: Notifier, tz: str, now: datetime | None = None) -> int:
    now = now or datetime.now(ZoneInfo(tz))
    items = due_reminders(store, now)
    if not items:
        return 0
    lines = []
    for d, left, _ in items:
        when = "today" if left == 0 else "tomorrow" if left == 1 else f"in {left} days"
        due = datetime.fromisoformat(d["due"])
        lines.append(f"{d['title']}\nDue {when}: {due:%d %B %Y, %I:%M %p}\n{d['url']}")
    first = items[0]
    more = f" and {len(items) - 1} more" if len(items) > 1 else ""
    body = "\n\n".join(lines) + "\n\nAssignment answers must be handwritten, scanned and uploaded by you."
    # Send first, then save. If sending fails, the reminder is tried again next time.
    notifier.send(f"IGNOU: {first[0]['title']} due in {first[1]} day(s){more}", body)
    for d, _, steps in items:
        store.mark_reminded(d["key"], d["due"], steps)
    return len(items)
