import json
import logging

import pytest

from ignou_agent.log import Redact
from ignou_agent.portal.guard import allowed
from ignou_agent.portal.lms import course_code, parse_due, units_from

HOSTS = {"lms.x", "sam.x"}


@pytest.mark.parametrize(
    "method,url,login,ok",
    [
        ("GET", "https://lms.x/course/view.php?id=1", False, True),
        ("GET", "https://lms.x/mod/assign/view.php?id=1", False, True),
        ("GET", "https://lms.x/mod/assign/view.php?id=1&action=editsubmission", False, False),
        ("GET", "https://lms.x/login/logout.php?sesskey=1", False, False),
        ("GET", "https://sam.x/index.php/site/logout", False, False),
        ("GET", "https://sam.x/index.php/examstudent/course-selection/all-additional-payment", False, False),
        ("GET", "https://sam.x/index.php/vidhyarthi/re-registration/history", False, True),
        ("POST", "https://sam.x/index.php/vidhyarthi/re-registration/index", False, False),
        ("POST", "https://lms.x/login/index.php", False, False),
        ("POST", "https://lms.x/login/index.php", True, True),
        ("POST", "https://lms.x/mod/assign/view.php", True, False),
        ("GET", "https://lms.x/lib/requirejs.php/1/core_form/submit.js", False, True),
        ("POST", "https://sam.x/index.php/site/otp", True, True),
        ("GET", "https://fonts.y/a.css", False, True),
        ("POST", "https://tracker.y/hit", False, False),
    ],
)  # fmt: skip
def test_the_browser_can_only_read(method, url, login, ok):
    assert allowed(method, url, HOSTS, login) is ok


def item(name, kind="resource", url="u"):
    return {"name": name, "kind": kind, "url": url, "text": name}


def test_unit_numbers_that_restart_in_each_block():
    got = units_from(
        [
            {"name": "General", "items": [item("Announcements", "forum")]},
            {"name": "Block 1 Basics of Computer Hardware", "items": [item("Unit-1 Computer Origin"), item("Video Lecture", "page")]},
            {"name": "Block 2 Basics of Software", "items": [item("Unit-1 Software Evolution"), item("Unit-2 Systems")]},
            {"name": "Online Submission", "items": [item("Learner Guide to Online Submission")]},
        ]
    )  # fmt: skip
    assert [(u.block, u.unit, u.title) for u in got] == [
        (1, 1, "Computer Origin"),
        (2, 1, "Software Evolution"),
        (2, 2, "Systems"),
    ]


def test_codes_and_dates():
    assert course_code("Course name BCSL-013 Computer Basics") == "BCSL-013"
    assert parse_due("Due: Saturday, 31 October 2026, 11:59 PM", "Asia/Kolkata") == "2026-10-31T23:59:00+05:30"
    assert parse_due("no date", "Asia/Kolkata") == ""


def test_logs_hide_secrets_and_student_numbers():
    r = logging.LogRecord("a", 20, "", 1, "key %s for %s", ("abcdef123", "2600000001"), None)
    Redact(["abcdef123"]).filter(r)
    assert r.getMessage() == "key [secret] for [number]"


def test_store_rejects_unknown_fields_and_units(store):
    with pytest.raises(ValueError):
        store.set_unit("x", colour="red")
    with pytest.raises(KeyError):
        store.set_unit("x", status="ready")
    assert json.dumps(store.units()) == "[]"


@pytest.mark.parametrize(
    "body,ok",
    [
        ('[{"methodname": "core_course_get_recent_courses"}]', True),
        ('[{"methodname": "core_course_get_recent_courses"}, {"methodname": "mod_assign_submit_for_grading"}]', False),
        ("", False),
        ("not json", False),
    ],
)
def test_moodle_background_calls_are_judged_by_what_they_do(body, ok):
    assert allowed("POST", "https://lms.x/lib/ajax/service.php?info=anything", HOSTS, False, body) is ok
