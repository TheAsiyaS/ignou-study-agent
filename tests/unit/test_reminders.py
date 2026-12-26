from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from ignou_agent.reminders import send_reminders

TZ = "Asia/Kolkata"
DUE = datetime(2027, 5, 31, 23, 59, tzinfo=ZoneInfo(TZ))


def add(store, due=DUE, done=False):
    return store.set_deadline("k", "BEVAE-181 June 2027", due.isoformat(), "http://x", done)


def on(store, inbox, days, due=DUE):
    return send_reminders(store, inbox, TZ, due - timedelta(days=days))


def test_five_reminders_each_once(store, inbox):
    add(store)
    sent = [d for d in range(40, -1, -1) if on(store, inbox, d) + on(store, inbox, d)]
    assert sent == [30, 14, 7, 3, 1]


def test_laptop_off_sends_one_catch_up_mail(store, inbox):
    add(store)
    assert [on(store, inbox, d) for d in (5, 4, 3)] == [1, 0, 1]
    assert "in 5 days" in inbox.sent[0][1]


def test_new_date_starts_again(store, inbox):
    add(store)
    on(store, inbox, 7)
    later = DUE + timedelta(days=20)
    assert add(store, later) == "changed"
    assert on(store, inbox, 14, later) == 1


def test_stops_when_done_or_past(store, inbox):
    add(store)
    store.finish_deadline("k")
    assert on(store, inbox, 7) == 0
    add(store)  # the next portal check must not undo the tick
    assert on(store, inbox, 3) == 0
    store.finish_deadline("k", False)
    assert on(store, inbox, -1) == 0


def test_failed_email_is_tried_again(store, inbox):
    add(store)

    class Broken:
        def send(self, *a):
            raise OSError("no internet")

    with pytest.raises(OSError):
        send_reminders(store, Broken(), TZ, DUE - timedelta(days=7))
    assert on(store, inbox, 7) == 1
