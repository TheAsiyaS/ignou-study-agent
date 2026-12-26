"""Read-only guard. The browser may look at IGNOU pages but may never change anything.

Every request the automated browser makes passes through `allowed`. Reading is
fine. Logging out, submitting, paying and registering are blocked in code, so a
bug or a strange page cannot trigger them.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlparse

BLOCKED = re.compile(
    r"logout|editsubmission|removesubmission|submit|/pay|payment|checkout|delete|"
    r"course-selection|training/student-registration|/create|/update|enrol/",
    re.I,
)
# Moodle loads the course list with POST. These calls only read data.
READ_AJAX = {
    "core_course_get_enrolled_courses_by_timeline_classification",
    "core_course_get_recent_courses",
    "core_output_load_template_with_dependencies",
    "core_get_string",
    "core_get_strings",
    "core_get_fragment",
    "core_session_time_remaining",
}
LOGIN = re.compile(r"/login/|/site/")  # the person types here; the agent only waits
ASSET = re.compile(r"\.(?:js|css|png|jpe?g|gif|svg|ico|woff2?)$", re.I)


class BlockedRequest(RuntimeError):
    pass


def _ajax_calls(body: str) -> set[str]:
    try:
        return {str(c["methodname"]) for c in json.loads(body)}
    except (ValueError, TypeError, KeyError):
        return set()


def allowed(method: str, url: str, hosts: set[str], logging_in: bool = False, body: str = "") -> bool:
    p = urlparse(url)
    if p.netloc not in hosts:
        # Fonts, scripts and similar from other sites: reading only.
        return method in ("GET", "HEAD") or p.scheme in ("data", "blob")
    if method == "GET" and ASSET.search(p.path):
        return True
    if BLOCKED.search(p.path) or "action=" in p.query and BLOCKED.search(p.query):
        return False
    if method in ("GET", "HEAD", "OPTIONS"):
        return True
    if method == "POST" and p.path.endswith("/lib/ajax/service.php"):
        calls = _ajax_calls(body)
        return bool(calls) and calls <= READ_AJAX
    return method == "POST" and logging_in and bool(LOGIN.search(p.path))
