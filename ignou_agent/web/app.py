"""The study dashboard. It runs only on this computer."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..config import Settings
from ..helpers import ask as ask_textbook
from ..llm.base import QuotaUsedUp
from ..llm.client import Client
from ..store import Store

templates = Jinja2Templates(Path(__file__).parent / "templates")
SAFE = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
}


def create_app(s: Settings, store: Store, make_client: Callable[[], Client]) -> FastAPI:
    app = FastAPI(title="IGNOU study agent", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    cat = s.catalogue()

    @app.middleware("http")
    async def guard(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method == "POST":  # block other websites from pressing buttons here
            origin = request.headers.get("origin")
            if origin and urlparse(origin).netloc != request.headers.get("host"):
                return HTMLResponse("Blocked", status_code=403)
        response = await call_next(request)
        response.headers.update(SAFE)
        return response

    def view(request: Request, **extra: object) -> HTMLResponse:
        now = datetime.now(ZoneInfo(s.timezone))
        deadlines = []
        for d in store.deadlines(open_only=True):
            due = datetime.fromisoformat(d["due"])
            if due > now:
                left = (due.date() - now.astimezone(due.tzinfo).date()).days
                deadlines.append({**d, "left": left, "when": f"{due:%d %b %Y}"})
        courses = []
        for c in cat.courses:
            units = [{**u, "problems": store.issues(u["id"])} for u in store.units(c.code)]
            ready = sum(u["status"] in ("ready", "review") for u in units)
            courses.append(
                {"code": c.code, "title": c.title, "units": units, "ready": ready,
                 "studied": sum(u["studied"] for u in units), "papers": store.papers(c.code)}
            )  # fmt: skip
        data = {"courses": courses, "deadlines": deadlines, "checks": store.checks(), "facts": store.facts(),
                "notices": store.notices()[:8], **extra}  # fmt: skip
        return templates.TemplateResponse(request, "home.html", data)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request) -> HTMLResponse:
        return view(request)

    @app.get("/healthz")
    def health() -> dict[str, str]:
        store.checks()
        return {"status": "ok"}

    @app.get("/notes/{uid}")
    def note(uid: str) -> FileResponse:
        u = store.unit(uid)
        path = Path(u["note"]) if u and u["note"] else None
        if not path or not path.is_file() or not path.resolve().is_relative_to(s.notes_dir.resolve()):
            raise HTTPException(404, "These notes are not ready yet.")
        return FileResponse(path, media_type="application/pdf", content_disposition_type="inline", filename=path.name)

    @app.post("/units/{uid}/studied")
    def studied(uid: str, value: Annotated[int, Form(ge=0, le=1)]) -> RedirectResponse:
        try:
            store.set_unit(uid, studied=value)
        except KeyError:
            raise HTTPException(404) from None
        return RedirectResponse(f"/#{uid}", 303)

    @app.post("/deadlines/done")
    def done(key: Annotated[str, Form(max_length=300)]) -> RedirectResponse:
        if not store.finish_deadline(key):
            raise HTTPException(404)
        return RedirectResponse("/", 303)

    @app.post("/ask", response_class=HTMLResponse)
    def ask(
        request: Request,
        question: Annotated[str, Form(min_length=3, max_length=500)],
        course: Annotated[str, Form(max_length=20)] = "",
    ) -> HTMLResponse:
        try:
            result = ask_textbook(question, course, store, make_client())
        except (QuotaUsedUp, ValueError) as e:
            result = {"found": False, "answer": "", "sources": [], "error": str(e)}
        return view(request, question=question, result=result)

    return app
