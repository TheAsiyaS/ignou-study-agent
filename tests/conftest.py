from __future__ import annotations

import os
import shutil

import pytest
import yaml

from ignou_agent.config import Settings
from ignou_agent.llm.client import Client
from ignou_agent.store import Store

from .fakes import QUESTIONS, FakeIgnou, FakeModel, make_paper_pdf, make_unit_pdf


class Inbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send(self, subject: str, body: str) -> None:
        self.sent.append((subject, body))


@pytest.fixture
def settings(tmp_path):
    courses = tmp_path / "courses.yaml"
    papers = [{"session": x, "url": f"https://papers.test/{x}"} for x in ("2025-06", "2025-12")]
    course = {"code": "BEVAE-181", "title": "Environmental Studies", "credits": 4, "papers": papers}
    courses.write_text(yaml.safe_dump({"programme": "BCA_NEWOL", "semester": 1, "courses": [course]}))
    s = Settings()
    s.data_dir, s.courses_file = tmp_path / "data", courses
    s.browser_path = os.getenv("BROWSER_PATH") or shutil.which("google-chrome") or ""
    s.headless, s.request_gap_s, s.drive_enabled = True, 0, False
    s.smtp_user = s.smtp_password = s.email_to = s.gemini_api_key = s.backup_api_key = ""
    return s


@pytest.fixture
def store(settings):
    return Store(settings.db_path)


@pytest.fixture
def inbox():
    return Inbox()


@pytest.fixture
def model():
    return FakeModel()


@pytest.fixture
def client(model, store):
    return Client([model], store, sleep=lambda s: None)


@pytest.fixture(scope="session")
def unit_pdf():
    return make_unit_pdf()


def fake_fetch(url: str) -> bytes:
    year, month = url.rsplit("/", 1)[1].split("-")
    return make_paper_pdf("BEVAE-181", f"{'June' if month == '06' else 'December'}, {year}", QUESTIONS)


@pytest.fixture
def fetch():
    return fake_fetch


@pytest.fixture
def ignou(settings):
    site = FakeIgnou()
    settings.lms_url, settings.samarth_url = site.url, f"{site.url}/index.php"
    settings.notice_urls = [f"{site.url}/notices"]
    yield site
    site.close()
