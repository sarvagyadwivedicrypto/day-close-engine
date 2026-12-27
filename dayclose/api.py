"""HTTP API and the static web app."""

import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import __version__, service
from . import operations as ops
from .config import settings
from .db import get_db
from .engine import SEVERITY
from .facts import facts_for, load_masters, standing_events
from .models import DayLock, OperationEvent, Person, RoleAssignment, Route
from .security import login, logout, person_for_token, roles_of

STATIC = Path(__file__).parent / "static"
SEES_EVERYTHING = {ops.FOUNDER, ops.HEAD}

app = FastAPI(title="Day-Close Engine", version=__version__)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith(("/docs", "/openapi")):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(service.Refused)
async def refused(_request: Request, error: service.Refused):
    return JSONResponse({"detail": error.reason}, status_code=error.status)


Db = Annotated[Session, Depends(get_db)]


def bearer(authorization: Annotated[str, Header()] = "") -> str:
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Please sign in")
    return token


def current_person(db: Db, token: Annotated[str, Depends(bearer)]) -> Person:
    person = person_for_token(db, token)
    if person is None:
        raise HTTPException(401, "Please sign in again")
    return person


Me = Annotated[Person, Depends(current_person)]


class LoginBody(BaseModel):
    person_id: Annotated[str, Field(min_length=1, max_length=24)]
    pin: Annotated[str, Field(min_length=4, max_length=12)]


class OperationBody(BaseModel):
    idempotency_key: uuid.UUID
    op: Annotated[str, Field(max_length=30)]
    business_date: date
    payload: dict


@app.get("/healthz")
def health(db: Db):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "writes_enabled": settings.writes_enabled}


@app.get("/api/config")
def config(db: Db):
    people = []
    if settings.demo_mode:
        for person in db.scalars(select(Person).where(Person.active)):
            names = [ops.ROLE_NAMES[r.role] for r in roles_of(db, person.id)]
            people.append({"id": person.id, "name": person.name, "roles": names})
    return {"demo": settings.demo_mode, "today": settings.today(), "people": people}


@app.post("/api/login")
def sign_in(body: LoginBody, db: Db):
    token = login(db, body.person_id, body.pin)
    if token is None:
        raise HTTPException(401, "Wrong ID or PIN, or too many attempts. Try again later.")
    return {"token": token}


@app.post("/api/logout", status_code=204)
def sign_out(db: Db, token: Annotated[str, Depends(bearer)]):
    logout(db, token)


@app.get("/api/me")
def me(person: Me, db: Db):
    held = roles_of(db, person.id)
    names = {r.role for r in held}
    return {
        "id": person.id,
        "name": person.name,
        "today": settings.today(),
        "roles": [
            {"role": r.role, "name": ops.ROLE_NAMES[r.role], "site": r.site_code} for r in held
        ],
        "operations": [op for op, (_, allowed, _) in ops.OPERATIONS.items() if allowed & names],
        "sees_everything": bool(names & SEES_EVERYTHING),
        "can_lock": ops.FOUNDER in names,
    }


@app.get("/api/masters")
def masters(_person: Me, db: Db):
    m = load_masters(db)
    couriers = db.execute(
        select(Person.id, Person.name, RoleAssignment.site_code)
        .join(RoleAssignment, RoleAssignment.person_id == Person.id)
        .where(Person.active, RoleAssignment.role == ops.DELIVERY)
        .order_by(Person.name)
    )
    return {
        "plant": m.plant,
        "hubs": [{"code": c, "name": n} for c, n in m.hubs.items()],
        "vendors": [{"code": c, "name": n} for c, n in m.vendors.items()],
        "containers": [
            {"code": c.code, "name": c.name, "kind": c.kind} for c in m.containers.values()
        ],
        "products": [
            {
                "code": p.code,
                "name": p.name,
                "unit": p.unit,
                "container": p.container,
                "bottled": p.litres is not None,
            }
            for p in m.products.values()
        ],
        "routes": [
            {"code": r.code, "name": r.name, "hub": r.hub_code}
            for r in db.scalars(select(Route).order_by(Route.code))
        ],
        "delivery_people": [{"id": i, "name": n, "hub": h} for i, n, h in couriers],
    }


@app.post("/api/operations", status_code=201)
def record(body: OperationBody, person: Me, db: Db):
    outcome = service.submit(
        db, person, str(body.idempotency_key), body.op, body.business_date, body.payload
    )
    event = outcome.event
    content = {
        "event_id": event.id,
        "status": event.status,
        "reason": event.reason,
        "replayed": outcome.replayed,
    }
    if event.status == "refused":
        content["detail"] = event.reason
        return JSONResponse(content, status_code=event.http_status)
    return JSONResponse(content, status_code=200 if outcome.replayed else 201)


@app.get("/api/days/{day}/work")
def work(day: date, person: Me, db: Db):
    """The open work that this person's roles need to see to make their entries."""
    held = roles_of(db, person.id)
    names = {r.role for r in held}
    m = load_masters(db)
    facts = facts_for(db, m, day)
    plant_side = bool(
        names & {ops.FOUNDER, ops.HEAD, ops.SUPERVISOR, ops.PACKER, ops.DRIVER, ops.COORDINATOR}
    )
    hubs = set(m.hubs) if plant_side else {r.site_code for r in held if r.role == ops.HUB}
    see_routes = bool(names & {ops.FOUNDER, ops.HEAD, ops.HUB})
    last_lock = db.scalar(select(func.max(DayLock.business_date)))
    return {
        "locked": last_lock is not None and day <= last_lock,
        "challans": [
            {
                "trip": c.trip,
                "hub": c.hub,
                "products": c.products,
                "crates": c.crates,
                "dispatched": c.dispatched,
                "received": c.received_products is not None,
            }
            for c in facts.challans
            if c.hub in hubs
        ],
        "routes": [
            {
                "hub": r.hub,
                "route": r.route,
                "person": r.person,
                "person_name": m.people[r.person],
                "issued": r.issued,
                "returned": r.returns is not None,
            }
            for r in facts.routes
            if see_routes and r.hub in hubs
        ],
        "empties": [
            {"trip": e.trip, "hub": e.hub, "containers": e.sent, "received": e.received is not None}
            for e in facts.empties
            if e.hub in hubs
        ],
        "lots": sorted({*facts.draws, *facts.packed}) if plant_side else [],
        "counted": sorted(set(facts.counts) & hubs),
        "washed": sorted(facts.washed) if plant_side else [],
        "collected": ([f"{c.vendor}:{c.shift}" for c in facts.collections] if plant_side else []),
    }


@app.get("/api/days/{day}")
def day_board(day: date, person: Me, db: Db):
    held = roles_of(db, person.id)
    names = {r.role for r in held}
    view = service.day_view(db, day)
    if names & SEES_EVERYTHING:
        return view
    sites = {r.site_code for r in held if r.role in {ops.HUB, ops.SUPERVISOR} and r.site_code}
    if not sites:
        raise HTTPException(403, "Your role does not include the day board")
    gates = []
    for gate in view["gates"]:
        lines = [x for x in gate["lines"] if x["site"] in sites]
        if lines:
            worst = max((x["status"] for x in lines), key=SEVERITY.index)
            gates.append(gate | {"lines": lines, "status": worst})
    return view | {
        "gates": gates,
        "charges": [c for c in view["charges"] if c["site"] in sites],
        "sites": [s for s in view["sites"] if s["code"] in sites],
        "blockers": [],
    }


@app.post("/api/days/{day}/sites/{site}/sign", status_code=201)
def sign(day: date, site: str, person: Me, db: Db):
    signoff = service.sign_site(db, person, day, site)
    return {"reconciliation_id": signoff.reconciliation_id}


@app.post("/api/days/{day}/lock", status_code=201)
def lock(day: date, person: Me, db: Db):
    return {"seal": service.lock_the_day(db, person, day).seal}


@app.get("/api/days/{day}/journal")
def journal(day: date, person: Me, db: Db):
    """Every attempt for the day. Site staff see only their own entries."""
    names = {r.role for r in roles_of(db, person.id)}
    query = select(OperationEvent).where(OperationEvent.business_date == day)
    if not names & SEES_EVERYTHING:
        query = query.where(OperationEvent.actor_id == person.id)
    people = dict(db.execute(select(Person.id, Person.name)).all())
    standing = {e.id for e in standing_events(db, day - timedelta(days=1), day)}
    return [
        {
            "id": e.id,
            "op": e.op,
            "label": ops.OPERATIONS[e.op][2],
            "by": people[e.actor_id],
            "site": e.site_code,
            "status": e.status,
            "reason": e.reason,
            "payload": e.payload,
            "at": service._iso(e.created_at),
            "reversed": e.status == "applied" and e.op != "reverse" and e.id not in standing,
            "reversible": e.id in standing
            and (e.actor_id == person.id or bool(names & SEES_EVERYTHING)),
        }
        for e in db.scalars(query.order_by(OperationEvent.id.desc()).limit(500))
    ]


@app.get("/api/months/{month}")
def month(month: str, person: Me, db: Db):
    """Shortages and score penalties. Delivery staff see only their own row."""
    try:
        first = date.fromisoformat(f"{month}-01")
    except ValueError:
        raise HTTPException(422, "Use a month like 2026-12") from None
    names = {r.role for r in roles_of(db, person.id)}
    only = None if names & SEES_EVERYTHING else person.id
    return service.month_view(db, first, only)


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC / "index.html")


@app.get("/sw.js", include_in_schema=False)
def service_worker():  # served from the root so that it covers the whole app
    return FileResponse(STATIC / "sw.js", media_type="text/javascript")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
