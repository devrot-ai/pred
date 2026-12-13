from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .compare import compare, summary
from .demo import Sandbox, is_sandbox
from .live import changes


class Scenario(BaseModel):
    fault: Literal["database", "receipt", "none"] = "database"


class Fork(BaseModel):
    checkpoint: int = Field(ge=0)
    window: int = Field(ge=1, le=365)


def create_app(path="aegis.sqlite3", *, rates=None, queued=False):
    demo = Sandbox(path, queued=queued)
    app = FastAPI(title="Aegis Replay")

    def check(rid, *, sandbox=False):
        try:
            return demo.get(rid) if sandbox else demo.store.read(rid)
        except KeyError:
            raise HTTPException(404, "Unknown run") from None

    @app.get("/healthz")
    def health():
        with demo.store.db() as db:
            db.execute("SELECT 1")
        return {
            "storage": "postgresql" if demo.store.postgres else "sqlite",
            "queued": queued,
        }

    @app.get("/api/runs")
    def history():
        return demo.store.history()

    @app.get("/api/live")
    async def live():
        return StreamingResponse(
            changes(path),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/runs/{rid}/compare/{baseline}")
    def diff(rid: str, baseline: str):
        try:
            return compare(check(baseline), check(rid), rates)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/runs", status_code=202 if queued else 201)
    def start(scenario: Scenario):
        return demo.start(scenario.fault)

    @app.get("/api/runs/{rid}")
    def inspect(rid: str):
        run = check(rid)
        if is_sandbox(run):
            run = demo.inspect(rid)
        return {**run, "summary": summary(run, rates)}

    @app.post("/api/runs/{rid}/fork", status_code=202 if queued else 201)
    def fork(rid: str, body: Fork):
        check(rid, sandbox=True)
        try:
            return demo.replay(rid, body.checkpoint, body.window)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/runs/{rid}/test")
    def test(rid: str):
        run = check(rid, sandbox=True)
        if run["status"] in ("running", "queued"):
            raise HTTPException(409, "Select a completed scenario")
        return PlainTextResponse(
            demo.regression(rid),
            headers={
                "Content-Disposition": f'attachment; filename="test_refund_{run["id"][:8]}.py"'
            },
        )

    app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
    return app
