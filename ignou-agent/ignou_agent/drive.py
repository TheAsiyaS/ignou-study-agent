"""Google Drive upload. Uses the `drive.file` permission, so it can only see files it made."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .config import Settings

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER = "application/vnd.google-apps.folder"


def connect(s: Settings, interactive: bool = False) -> Any:
    from google.auth.transport.requests import Request as AuthRequest
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    token, client = s.data_dir / "drive_token.json", s.data_dir / "drive_client.json"
    creds = Credentials.from_authorized_user_file(str(token), SCOPES) if token.exists() else None
    if creds and creds.expired and creds.refresh_token and not interactive:
        creds.refresh(AuthRequest())
    elif not creds or not creds.valid:
        if not interactive:
            raise RuntimeError("Drive is not connected. Run `python -m ignou_agent drive-login`.")
        if not client.exists():
            raise RuntimeError(f"Put the Google OAuth client file at {client} first (see docs/SETUP.md).")
        creds = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES).run_local_server(port=0)
    token.write_text(creds.to_json(), encoding="utf-8")
    token.chmod(0o600)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


class Drive:
    def __init__(self, service: Any, root: str, semester: int):
        self.files, self.root, self.semester = service.files(), root, semester
        self._folders: dict[tuple[str, str], str] = {}

    def _find(self, name: str, parent: str, extra: str = "") -> dict | None:
        safe = name.replace("\\", "\\\\").replace("'", "\\'")
        q = f"name='{safe}' and trashed=false {extra}" + (f" and '{parent}' in parents" if parent else "")
        found = self.files.list(q=q, fields="files(id,md5Checksum)", pageSize=1).execute()["files"]
        return found[0] if found else None

    def _folder(self, name: str, parent: str) -> str:
        key = (parent, name)
        if key not in self._folders:
            hit = self._find(name, parent, f"and mimeType='{FOLDER}'")
            if not hit:
                body = {"name": name, "mimeType": FOLDER} | ({"parents": [parent]} if parent else {})
                hit = self.files.create(body=body, fields="id").execute()
            self._folders[key] = hit["id"]
        return self._folders[key]

    def upload(self, unit: dict, path: Path) -> str:
        """Upload or replace one note. The same file is never uploaded twice."""
        from googleapiclient.http import MediaFileUpload

        parent = ""
        for name in (self.root, f"Semester {self.semester}", unit["course"], f"Block {unit['block']}"):
            parent = self._folder(name, parent)
        old = self._find(path.name, parent)
        if old and old.get("md5Checksum") == hashlib.md5(path.read_bytes()).hexdigest():
            return old["id"]
        media = MediaFileUpload(str(path), mimetype="application/pdf")
        if old:
            return self.files.update(fileId=old["id"], media_body=media, fields="id").execute()["id"]
        return self.files.create(
            body={"name": path.name, "parents": [parent]}, media_body=media, fields="id"
        ).execute()["id"]
