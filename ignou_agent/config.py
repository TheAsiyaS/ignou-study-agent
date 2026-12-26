"""Settings from .env and the course list from config/courses.yaml."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent


class Paper(BaseModel):
    session: str = Field(pattern=r"^20\d\d-(06|12)$")
    url: str


class Course(BaseModel):
    code: str
    title: str
    credits: int
    lms_id: int = 0  # course number on the LMS, used if the course list does not load
    aliases: list[str] = []
    vision: bool = False
    papers: list[Paper] = []


class Catalogue(BaseModel):
    programme: str
    semester: int
    courses: list[Course]

    def course(self, code: str) -> Course:
        for c in self.courses:
            if c.code == code.upper():
                return c
        raise KeyError(f"{code} is not in courses.yaml")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _int(name: str, default: int) -> int:
    return int(_env(name) or default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR") or ROOT / "data"))
    courses_file: Path = field(default_factory=lambda: Path(_env("COURSES_FILE") or ROOT / "config" / "courses.yaml"))
    lms_url: str = field(default_factory=lambda: _env("LMS_URL", "https://lms.ignouonline.ac.in").rstrip("/"))
    samarth_url: str = field(
        default_factory=lambda: _env("SAMARTH_URL", "https://ignou.samarth.edu.in/index.php").rstrip("/")
    )
    notice_urls: list[str] = field(
        default_factory=lambda: [
            u.strip()
            for u in _env("NOTICE_URLS", "https://www.ignou.ac.in/pages/182,https://www.ignou.ac.in/pages/183").split(
                ","
            )
            if u.strip()
        ]
    )
    browser_channel: str = field(default_factory=lambda: _env("BROWSER_CHANNEL"))
    browser_path: str = field(default_factory=lambda: _env("BROWSER_PATH"))
    headless: bool = field(default_factory=lambda: _env("HEADLESS", "false").lower() == "true")
    request_gap_s: float = field(default_factory=lambda: float(_env("REQUEST_GAP_S", "1.5")))

    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY"))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    gemini_rpm: int = field(default_factory=lambda: _int("GEMINI_RPM", 12))
    gemini_rpd: int = field(default_factory=lambda: _int("GEMINI_RPD", 450))
    backup_api_key: str = field(default_factory=lambda: _env("BACKUP_API_KEY"))
    backup_base_url: str = field(default_factory=lambda: _env("BACKUP_BASE_URL", "https://api.groq.com/openai/v1"))
    backup_model: str = field(default_factory=lambda: _env("BACKUP_MODEL", "openai/gpt-oss-120b"))
    backup_rpm: int = field(default_factory=lambda: _int("BACKUP_RPM", 8))
    backup_rpd: int = field(default_factory=lambda: _int("BACKUP_RPD", 90))
    max_repairs: int = field(default_factory=lambda: _int("MAX_REPAIRS", 2))

    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST", "smtp.gmail.com"))
    smtp_port: int = field(default_factory=lambda: _int("SMTP_PORT", 587))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    email_to: str = field(default_factory=lambda: _env("EMAIL_TO"))

    drive_enabled: bool = field(default_factory=lambda: _env("DRIVE_ENABLED", "false").lower() == "true")
    drive_root: str = field(default_factory=lambda: _env("DRIVE_ROOT", "IGNOU Notes"))
    timezone: str = field(default_factory=lambda: _env("TIMEZONE", "Asia/Kolkata"))

    @property
    def db_path(self) -> Path:
        return self.data_dir / "agent.db"

    @property
    def notes_dir(self) -> Path:
        return self.data_dir / "notes"

    @property
    def source_dir(self) -> Path:
        return self.data_dir / "source"

    def catalogue(self) -> Catalogue:
        return Catalogue.model_validate(yaml.safe_load(self.courses_file.read_text(encoding="utf-8")))


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env")
    return Settings()
