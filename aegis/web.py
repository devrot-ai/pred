from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .access import Access
from .compare import compare, summary
from .demo import NAME, is_sandbox
from .live import changes


class Scenario(BaseModel):
    fault: Literal["database", "receipt", "none"] = "database"


class Fork(BaseModel):
    checkpoint: int = Field(ge=0)
    window: int = Field(ge=1, le=365)


def create_app(
    path="aegis.sqlite3",
    *,
    rates=None,
    queued=False,
    workspaces=None,
    access_key=None,
    seed=False,
):
    access = Access(path, queued=queued, directory=workspaces, key=access_key)
    if seed:
        for db in access.databases():
            if not db.store.history(NAME):
                db.start()
    app = FastAPI(title="Aegis Replay")

    async def authenticate(request: Request, response: Response):
        request.state.workspace = access.resolve(request)
        response.headers["Cache-Control"] = "no-store"

    api = APIRouter(prefix="/api", dependencies=[Depends(authenticate)])

    @api.get("/session")
    def session(request: Request):
        space = request.state.workspace
        return {
            "name": space.name,
            "role": space.role,
            "protected": access.local is None,
        }

    def check(request, rid, *, sandbox=False):
        demo = request.state.workspace.demo
        try:
            return demo.get(rid) if sandbox else demo.store.read(rid)
        except KeyError:
            raise HTTPException(404, "Unknown run") from None

    @app.get("/healthz")
    def health():
        for demo in access.databases():
            with demo.store.db() as db:
                db.execute("SELECT 1")
        return {
            "storage": "postgresql"
            if access.databases()[0].store.postgres
            else "sqlite",
            "queued": queued,
        }

    @api.get("/runs")
    def history(request: Request):
        return request.state.workspace.demo.store.history()

    @api.get("/live")
    async def live(request: Request):
        return StreamingResponse(
            changes(request.state.workspace.demo.store.path),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @api.get("/runs/{rid}/compare/{baseline}")
    def diff(request: Request, rid: str, baseline: str):
        try:
            return compare(check(request, baseline), check(request, rid), rates)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.post("/runs", status_code=202 if queued else 201)
    def start(request: Request, scenario: Scenario):
        return request.state.workspace.demo.start(scenario.fault)

    @api.get("/runs/{rid}")
    def inspect(request: Request, rid: str):
        demo = request.state.workspace.demo
        run = check(request, rid)
        if is_sandbox(run):
            run = demo.inspect(rid)
        return {**run, "summary": summary(run, rates)}

    @api.post("/runs/{rid}/fork", status_code=202 if queued else 201)
    def fork(request: Request, rid: str, body: Fork):
        demo = request.state.workspace.demo
        check(request, rid, sandbox=True)
        try:
            return demo.replay(rid, body.checkpoint, body.window)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @api.get("/runs/{rid}/test")
    def test(request: Request, rid: str):
        demo = request.state.workspace.demo
        run = check(request, rid, sandbox=True)
        if run["status"] in ("running", "queued"):
            raise HTTPException(409, "Select a completed scenario")
        return PlainTextResponse(
            demo.regression(rid),
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="test_refund_{run["id"][:8]}.py"',
            },
        )

    app.include_router(api)
    app.mount("/", StaticFiles(directory=Path(__file__).with_name("static"), html=True))
    return app
