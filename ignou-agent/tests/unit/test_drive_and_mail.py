from types import SimpleNamespace

from ignou_agent import notify
from ignou_agent.drive import Drive


class FakeDrive:
    """Keeps files in a dict and understands the few queries we use."""

    def __init__(self):
        self.items, self.uploads = {}, 0

    def files(self):
        return self

    def _done(self, x):
        return SimpleNamespace(execute=lambda: x)

    def list(self, q, **k):
        name = q.split("name='")[1].split("' and")[0]
        parent = q.split("and '")[-1].split("' in")[0] if "in parents" in q else ""
        hit = [v for v in self.items.values() if v["name"] == name and v["parent"] == parent]
        return self._done({"files": hit})

    def _sum(self, media):
        import hashlib

        self.uploads += 1
        return hashlib.md5(media.getbytes(0, media.size())).hexdigest()

    def create(self, body, fields, media_body=None):
        i = f"id{len(self.items)}"
        self.items[i] = {"id": i, "name": body["name"], "parent": (body.get("parents") or [""])[0]}
        if media_body:
            self.items[i]["md5Checksum"] = self._sum(media_body)
        return self._done(self.items[i])

    def update(self, fileId, media_body, fields):
        self.items[fileId]["md5Checksum"] = self._sum(media_body)
        return self._done(self.items[fileId])


def test_same_note_is_never_uploaded_twice(tmp_path):
    f = tmp_path / "Unit-1.pdf"
    f.write_bytes(b"one")
    svc, unit = FakeDrive(), {"course": "BEVAE-181", "block": 1}
    a = Drive(svc, "IGNOU Notes", 1).upload(unit, f)
    b = Drive(svc, "IGNOU Notes", 1).upload(unit, f)  # a new run
    assert a == b and svc.uploads == 1
    f.write_bytes(b"two")
    assert Drive(svc, "IGNOU Notes", 1).upload(unit, f) == a and svc.uploads == 2
    assert [v["name"] for v in svc.items.values()] == [
        "IGNOU Notes",
        "Semester 1",
        "BEVAE-181",
        "Block 1",
        "Unit-1.pdf",
    ]


def test_email_uses_tls_and_one_line_subject(settings, monkeypatch):
    log = []

    class Smtp:
        def __init__(self, *a, **k): ...
        def __enter__(self):
            return self

        def __exit__(self, *a): ...
        def starttls(self):
            log.append("tls")

        def login(self, *a):
            log.append("login")

        def send_message(self, m):
            log.append(m["Subject"])

    monkeypatch.setattr(notify.smtplib, "SMTP", Smtp)
    settings.smtp_user = settings.smtp_password = settings.email_to = "a@b.test"
    notify.get_notifier(settings).send("Due\nBcc: x@y.test", "body")
    assert log == ["tls", "login", "Due Bcc: x@y.test"]


def test_without_email_messages_become_files(settings):
    notify.get_notifier(settings).send("Hello", "body")
    assert "Hello" in next((settings.data_dir / "outbox").iterdir()).read_text()
