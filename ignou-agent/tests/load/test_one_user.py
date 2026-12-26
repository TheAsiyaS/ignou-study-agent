"""Dashboard speed for one student with a full semester saved."""

import socket
import statistics
import threading
import time

import httpx
import pytest
import uvicorn

from ignou_agent.web.app import create_app

pytestmark = pytest.mark.load


@pytest.fixture
def server(settings, store):
    for i in range(64):
        uid = store.add_unit("BEVAE-181", i // 4 + 1, i % 4 + 1, f"Unit {i}", "B", "u")
        note = settings.notes_dir / f"{i}.pdf"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_bytes(b"%PDF" + b"0" * 1_500_000)
        store.set_unit(uid, status="ready", note=str(note))
    for i in range(200):
        store.add_notice(f"https://x/{i}", f"Exam notice {i}")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = uvicorn.Server(uvicorn.Config(create_app(settings, store, lambda: None), port=port, log_level="error"))
    threading.Thread(target=app.run, daemon=True).start()
    while not app.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    app.should_exit = True


def test_one_user_clicking_without_pause(server):
    times: dict[str, list[float]] = {"home": [], "open notes": [], "mark studied": []}
    with httpx.Client(base_url=server) as c:
        for i in range(200):
            uid = f"BEVAE-181-B{i % 64 // 4 + 1}-U{i % 4 + 1}"
            for name, call in (
                ("home", lambda: c.get("/")),
                ("open notes", lambda: c.get(f"/notes/{uid}")),  # noqa: B023
                ("mark studied", lambda: c.post(f"/units/{uid}/studied", data={"value": 1})),  # noqa: B023
            ):
                t = time.perf_counter()
                assert call().status_code in (200, 303)
                times[name].append((time.perf_counter() - t) * 1000)
    print()
    for name, t in times.items():
        p95 = statistics.quantiles(t, n=20)[-1]
        print(
            f"{name}: median {statistics.median(t):.0f} ms, p95 {p95:.0f} ms, max {max(t):.0f} ms, {len(t)} requests, 0 errors"
        )
        assert p95 < 500
