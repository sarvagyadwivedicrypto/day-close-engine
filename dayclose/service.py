"""The write gateway, site sign-off and the founder's day lock."""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import engine as eng
from . import operations as ops
from .config import settings
from .db import lock_day
from .facts import balances_to_json, facts_for, load_masters, standing_events
from .models import (
    Charge,
    Container,
    DayLock,
    OperationEvent,
    Person,
    RoleAssignment,
    Route,
    SiteSignoff,
    Vendor,
    VendorRate,
)
from .security import roles_of


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        self.status, self.reason = status, reason
        super().__init__(reason)


@dataclass
class Outcome:
    event: OperationEvent
    replayed: bool = False


def digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode()).hexdigest()


# --- Recording an entry -------------------------------------------------------


def submit(
    db: Session, actor: Person, idempotency_key: str, op: str, day: date, payload: dict
) -> Outcome:
    """Record one entry. Every attempt ends up in the journal, applied or refused.

    Sending the same idempotency key again returns the first result and writes nothing.
    """
    request_hash = digest([actor.id, op, day.isoformat(), payload])
    if found := _replay(db, idempotency_key, request_hash):
        return found
    if op not in ops.OPERATIONS:
        raise Refused(422, "Unknown operation")

    role = site = None
    try:
        lock_day(db, day)
        _check_day_open(db, day)
        schema, allowed, _ = ops.OPERATIONS[op]
        role = _role_for(roles_of(db, actor.id), allowed, None)
        if role is None:
            raise Refused(403, f"Your role cannot record: {ops.OPERATIONS[op][2].lower()}")
        entry = _parse(schema, payload)
        masters = load_masters(db)
        _check_codes(masters, entry)
        site = entry.hub_code() or (None if op in {"explain", "reverse"} else masters.plant)
        role = _role_for(roles_of(db, actor.id), allowed, site)
        if role is None:
            raise Refused(403, "You are not assigned to this site")
        facts = facts_for(db, masters, day)
        stored = entry.model_dump(mode="json")
        reverses = _check_rules(db, actor, role, op, entry, day, masters, facts, stored)
        base_key = f"{op}:{day.isoformat()}:{entry.key()}"
        event = OperationEvent(
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            op=op,
            business_date=day,
            site_code=site,
            actor_id=actor.id,
            role=role,
            payload=stored,
            status="applied",
            natural_key=base_key,
            natural_rev=_revision(db, base_key),
            reverses_id=reverses,
        )
        db.add(event)
        db.commit()
        return Outcome(event)
    except Refused as refusal:
        db.rollback()
        return _journal_refusal(
            db, actor, idempotency_key, request_hash, op, day, site, role, payload, refusal
        )
    except IntegrityError:
        db.rollback()
        if found := _replay(db, idempotency_key, request_hash):
            return found
        refusal = Refused(409, "This has already been recorded for the day")
        return _journal_refusal(
            db, actor, idempotency_key, request_hash, op, day, site, role, payload, refusal
        )


def _replay(db: Session, key: str, request_hash: str) -> Outcome | None:
    event = db.scalar(select(OperationEvent).where(OperationEvent.idempotency_key == key))
    if event is None:
        return None
    if event.request_hash != request_hash:
        raise Refused(409, "This idempotency key was already used for a different entry")
    return Outcome(event, replayed=True)


def _journal_refusal(
    db, actor, key, request_hash, op, day, site, role, payload, refusal: Refused
) -> Outcome:
    event = OperationEvent(
        idempotency_key=key,
        request_hash=request_hash,
        op=op,
        business_date=day,
        site_code=site,
        actor_id=actor.id,
        role=role,
        payload=payload,
        status="refused",
        reason=refusal.reason[:500],
        http_status=refusal.status,
    )
    db.add(event)
    try:
        db.commit()
    except IntegrityError:  # the same retry arrived twice at once
        db.rollback()
        if found := _replay(db, key, request_hash):
            return found
        raise
    return Outcome(event)


def _revision(db: Session, base_key: str) -> int:
    """0 for a first entry, one higher after each reversal. The unique index on
    (key, revision) is what stops a duplicate, even with two writers at once."""
    reversed_ids = select(OperationEvent.reverses_id).where(OperationEvent.reverses_id.is_not(None))
    return db.scalar(
        select(func.count())
        .select_from(OperationEvent)
        .where(OperationEvent.natural_key == base_key, OperationEvent.id.in_(reversed_ids))
    )


def _role_for(held: list[RoleAssignment], allowed: set[str], site: str | None) -> str | None:
    for assignment in held:
        if assignment.role in allowed and (
            site is None or assignment.site_code is None or assignment.site_code == site
        ):
            return assignment.role
    return None


def _parse(schema: type[ops.Entry], payload: dict) -> ops.Entry:
    try:
        return schema.model_validate(payload)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(x) for x in first["loc"])
        message = first["msg"].removeprefix("Value error, ")
        raise Refused(422, f"{where}: {message}" if where else message) from None


def _check_codes(masters: eng.Masters, entry: ops.Entry) -> None:
    kinds = {c.code: c.kind for c in masters.containers.values()}
    known = {
        "hubs": masters.hubs,
        "products": masters.products,
        "vendors": masters.vendors,
        "routes": masters.routes,
        "containers": masters.containers,
        "bottles": {c for c, k in kinds.items() if k == "bottle"},
        "crates": {c for c, k in kinds.items() if k == "crate"},
    }
    for kind, codes in entry.codes().items():
        if unknown := sorted(codes - set(known[kind])):
            raise Refused(422, f"Not on the {kind} list: {', '.join(unknown)}")


def _check_day_open(db: Session, day: date) -> None:
    if not settings.writes_enabled:
        raise Refused(503, "Entries are switched off at the moment")
    if day > settings.today():
        raise Refused(422, "The business date is in the future")
    latest = db.scalar(select(func.max(DayLock.business_date)))
    if latest and day <= latest:
        raise Refused(409, f"{latest:%d %b %Y} is locked, so entries up to that day are closed")


def _signed_sites(db: Session, day: date) -> set[str]:
    return set(db.scalars(select(SiteSignoff.site_code).where(SiteSignoff.business_date == day)))


def _require_unsigned(db: Session, day: date, masters: eng.Masters, sites: set[str]) -> None:
    for site in sorted(sites & _signed_sites(db, day)):
        name = masters.hubs.get(site, "The plant")
        raise Refused(409, f"{name} has already signed this day")


def _check_rules(
    db, actor, role, op, entry, day, masters: eng.Masters, facts: eng.DayFacts, stored: dict
) -> int | None:
    """Rules that depend on what has already happened. Returns the event being reversed."""
    if op == "reverse":
        return _check_reversal(db, actor, role, entry, day, masters)
    if op == "explain":
        _check_explanation(masters, facts, entry)
        return None

    sites = {entry.hub_code() or masters.plant}
    challan = None
    match op:
        case "opening_balance":
            if db.scalar(select(func.count()).select_from(DayLock)):
                raise Refused(409, "Opening balances are only for the first day of use")
        case "milk_collection":
            stored["on_time"] = _on_time(entry)
            stored["rate_on_file"], stored["rate_paise"] = _rate(db, entry, day)
        case "packaging":
            if masters.products[entry.product].litres is None:
                raise Refused(422, "Record this product under production, not packaging")
        case "dispatch":
            sites |= {load.hub for load in entry.loads}
        case "dispatch_confirm":
            found = [c for c in facts.challans if c.trip == entry.trip]
            if not found:
                raise Refused(409, "There is no challan for this trip")
            sites |= {c.hub for c in found}
        case "hub_receipt":
            challan = next(
                (c for c in facts.challans if (c.trip, c.hub) == (entry.trip, entry.hub)), None
            )
            if challan is None:
                raise Refused(409, "There is no challan for this trip and hub")
            if not challan.dispatched:
                raise Refused(409, "The driver has not confirmed this load yet")
            _same_items(challan.products, entry.products)
            _same_items(challan.crates, entry.crates)
        case "route_issue":
            _check_route(db, masters, entry)
        case "route_return":
            route = next(
                (r for r in facts.routes if (r.route, r.person) == (entry.route, entry.person)),
                None,
            )
            if route is None or route.hub != entry.hub:
                raise Refused(409, "Nothing was issued to this person on this route")
            for product, units in entry.undelivered.items():
                if units > route.issued.get(product, 0):
                    raise Refused(422, "More undelivered units than were issued")
        case "empties_dispatch":
            sites.add(masters.plant)
        case "empties_receipt":
            load = next(
                (e for e in facts.empties if (e.trip, e.hub) == (entry.trip, entry.from_hub)), None
            )
            if load is None:
                raise Refused(409, "The hub has not recorded this return load")
            _same_items(load.sent, entry.containers)
    _require_unsigned(db, day, masters, sites)
    return None


def _same_items(sent: dict[str, int], received: dict[str, int]) -> None:
    if set(sent) != set(received):
        raise Refused(422, "Confirm a quantity for every item on the load, and nothing else")


def _check_route(db: Session, masters: eng.Masters, entry: ops.RouteIssue) -> None:
    if db.get(Route, entry.route).hub_code != entry.hub:
        raise Refused(422, "This route belongs to another hub")
    if _role_for(roles_of(db, entry.person), {ops.DELIVERY}, entry.hub) is None:
        raise Refused(422, "This person does not deliver from this hub")


def _on_time(entry: ops.MilkCollection) -> bool:
    if entry.collected_at is None:
        return True
    cutoff: time = settings.morning_cutoff if entry.shift == "morning" else settings.evening_cutoff
    return entry.collected_at <= cutoff


def _rate(db: Session, entry: ops.MilkCollection, day: date) -> tuple[bool, int | None]:
    """The rate in force on the day is copied into the entry, so a later rate
    change can never rewrite the past."""
    rate = db.scalar(
        select(VendorRate)
        .where(VendorRate.vendor_code == entry.vendor, VendorRate.effective_from <= day)
        .order_by(VendorRate.effective_from.desc())
        .limit(1)
    )
    if rate is None:
        return False, None
    if db.get(Vendor, entry.vendor).pricing_mode == "fat_snf":
        return entry.fat is not None and entry.snf is not None, rate.rate_paise
    return True, rate.rate_paise


def _check_explanation(masters: eng.Masters, facts: eng.DayFacts, entry: ops.Explain) -> None:
    result = eng.reconcile(masters, facts, settings.milkmaster_boundary_confirmed)
    line = next((x for g in result.gates for x in g.lines if x.key == entry.line), None)
    if line is None or line.status != eng.OPEN:
        raise Refused(409, "There is no open difference with this reference")
    if not line.explainable:
        raise Refused(409, "This difference has to be corrected, not explained")
    if entry.quantity != line.difference:
        raise Refused(409, f"The open difference is {eng._n(line.difference)}")


# An entry that others were built on can only be reversed after those are.
_BUILT_ON = {
    "dispatch": ("dispatch_confirm", lambda a, b: a["trip"] == b["trip"]),
    "dispatch_confirm": ("hub_receipt", lambda a, b: a["trip"] == b["trip"]),
    "route_issue": (
        "route_return",
        lambda a, b: (a["route"], a["person"]) == (b["route"], b["person"]),
    ),
    "empties_dispatch": (
        "empties_receipt",
        lambda a, b: (a["trip"], a["hub"]) == (b["trip"], b["from_hub"]),
    ),
}


def _check_reversal(db, actor, role, entry: ops.Reverse, day, masters) -> int:
    standing = standing_events(db, day - timedelta(days=1), day)
    target = next((e for e in standing if e.id == entry.event_id), None)
    if target is None:
        raise Refused(409, "There is no such entry to reverse on this day")
    overseers = {ops.HEAD, ops.FOUNDER}
    if target.actor_id != actor.id and not overseers & {r.role for r in roles_of(db, actor.id)}:
        raise Refused(403, "Only the person who made the entry, or their head, can reverse it")
    if target.op in _BUILT_ON:
        later_op, matches = _BUILT_ON[target.op]
        if any(e.op == later_op and matches(target.payload, e.payload) for e in standing):
            label = ops.OPERATIONS[later_op][2].lower()
            raise Refused(409, f"Reverse the {label} entry first")
    if target.op != "explain":
        sites = {target.site_code or masters.plant}
        if target.op == "dispatch":
            sites |= {load["hub"] for load in target.payload["loads"]}
        if target.op == "empties_dispatch":
            sites.add(masters.plant)
        _require_unsigned(db, day, masters, sites)
    return target.id


# --- Signing and locking ------------------------------------------------------


def reconciliation_id(day: date, site: str) -> str:
    return f"DRC-{day:%Y%m%d}-{site}"


def site_blockers(result: eng.DayResult, site: str, plant: str) -> list[eng.Line]:
    """What still stops this site signing. A difference in transit does not: it is
    for the Head of Distribution, and it still stops the founder's lock."""
    own_gates = {"G8", "G9"} if site != plant else {"G1–G2", "G3", "G4", "G10"}
    blockers = []
    for gate in result.gates:
        for line in gate.lines:
            if line.site != site or line.status not in eng.BLOCKING or line.in_transit:
                continue
            if gate.code in own_gates or line.status == eng.MISSING:
                blockers.append(line)
    return blockers


def sign_site(db: Session, actor: Person, day: date, site: str) -> SiteSignoff:
    lock_day(db, day)
    _check_day_open(db, day)
    masters = load_masters(db)
    if site != masters.plant and site not in masters.hubs:
        raise Refused(404, "Unknown site")
    needed = ops.SUPERVISOR if site == masters.plant else ops.HUB
    if _role_for(roles_of(db, actor.id), {needed}, site) is None:
        raise Refused(403, "Only the person in charge of this site can sign it")
    _require_unsigned(db, day, masters, {site})
    result = eng.reconcile(
        masters, facts_for(db, masters, day), settings.milkmaster_boundary_confirmed
    )
    if blockers := site_blockers(result, site, masters.plant):
        first = blockers[0]
        more = f" and {len(blockers) - 1} more" if len(blockers) > 1 else ""
        raise Refused(409, f"Not ready to sign. {first.label}: {first.note}{more}")
    rates = dict(db.execute(select(Container.code, Container.deduction_paise)).all())
    signoff = SiteSignoff(
        business_date=day,
        site_code=site,
        signed_by=actor.id,
        reconciliation_id=reconciliation_id(day, site),
    )
    db.add(signoff)
    for c in result.charges:
        if c.site == site:
            rate = rates[c.container] if c.kind == "shortage" else 0
            db.add(
                Charge(
                    business_date=day,
                    site_code=site,
                    person_id=c.person,
                    role=c.role,
                    container_code=c.container,
                    kind=c.kind,
                    basis=c.basis,
                    quantity=c.quantity,
                    rate_paise=rate,
                    amount_paise=rate * c.quantity,
                )
            )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Refused(409, "This site has already been signed") from None
    return signoff


def lock_blockers(db: Session, masters: eng.Masters, result: eng.DayResult, day: date) -> list[str]:
    lines = [(g.code, x) for g in result.gates for x in g.lines if x.status in eng.BLOCKING]
    lines.sort(key=lambda pair: pair[1].status != eng.OPEN)  # unexplained differences first
    blockers = [f"{code}: {x.label}. {x.note}" for code, x in lines]
    signed = _signed_sites(db, day)
    names = {masters.plant: "The plant", **masters.hubs}
    blockers += [f"{name} has not signed" for site, name in names.items() if site not in signed]
    last = db.scalar(select(func.max(DayLock.business_date)))
    earlier = [e.business_date for e in standing_events(db, last, day) if e.business_date < day]
    if earlier:
        blockers.insert(0, f"{min(earlier):%d %b %Y} has to be locked first")
    return blockers


def lock_the_day(db: Session, actor: Person, day: date) -> DayLock:
    lock_day(db, day, closing=True)
    _check_day_open(db, day)
    if _role_for(roles_of(db, actor.id), {ops.FOUNDER}, None) is None:
        raise Refused(403, "Only the founder can lock the day")
    masters = load_masters(db)
    result = eng.reconcile(
        masters, facts_for(db, masters, day), settings.milkmaster_boundary_confirmed
    )
    if blockers := lock_blockers(db, masters, result, day):
        raise Refused(409, "The day does not balance yet. " + blockers[0])
    snapshot = {"gates": gates_json(result.gates), "charges": charges_json(db, masters, day)}
    balances = balances_to_json(result.closing)
    lock = DayLock(
        business_date=day,
        locked_by=actor.id,
        snapshot=snapshot,
        balances=balances,
        seal=_seal(db, day, snapshot, balances),
    )
    db.add(lock)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Refused(409, "This day is already locked") from None
    return lock


def _seal(db: Session, day: date, snapshot: dict, balances: dict) -> str:
    """A fingerprint of everything the founder signed: applied entries, results,
    charges, sign-offs and closing balances."""
    entries = [
        [e.id, e.op, e.actor_id, e.payload, e.reverses_id, _iso(e.created_at)]
        for e in db.scalars(
            select(OperationEvent)
            .where(OperationEvent.business_date == day, OperationEvent.status == "applied")
            .order_by(OperationEvent.id)
        )
    ]
    posted = [
        [
            c.site_code,
            c.person_id,
            c.role,
            c.container_code,
            c.kind,
            c.basis,
            c.quantity,
            c.rate_paise,
            c.amount_paise,
        ]
        for c in db.scalars(select(Charge).where(Charge.business_date == day).order_by(Charge.id))
    ]
    signed = [
        [s.reconciliation_id, s.signed_by, _iso(s.signed_at)]
        for s in db.scalars(
            select(SiteSignoff)
            .where(SiteSignoff.business_date == day)
            .order_by(SiteSignoff.site_code)
        )
    ]
    return digest([day.isoformat(), entries, posted, signed, snapshot, balances])


def seal_is_intact(db: Session, lock: DayLock) -> bool:
    return lock.seal == _seal(db, lock.business_date, lock.snapshot, lock.balances)


# --- Reading ------------------------------------------------------------------


def number(value: Decimal | None) -> str | None:
    return None if value is None else eng._n(Decimal(value))


def gates_json(gates: list[eng.Gate]) -> list[dict]:
    return [
        {
            "code": g.code,
            "title": g.title,
            "status": g.status,
            "lines": [
                {
                    "key": x.key,
                    "site": x.site,
                    "label": x.label,
                    "status": x.status,
                    "expected": number(x.expected),
                    "actual": number(x.actual),
                    "difference": number(x.difference),
                    "unit": x.unit,
                    "note": x.note,
                    "explainable": x.explainable and x.status == eng.OPEN,
                }
                for x in g.lines
            ],
        }
        for g in gates
    ]


def charges_json(db: Session, masters: eng.Masters, day: date) -> list[dict]:
    return [
        charge_json(masters, c)
        for c in db.scalars(select(Charge).where(Charge.business_date == day).order_by(Charge.id))
    ]


def charge_json(masters: eng.Masters, c: Charge) -> dict:
    return {
        "date": c.business_date.isoformat(),
        "site": c.site_code,
        "person_id": c.person_id,
        "person": masters.people[c.person_id],
        "role": ops.ROLE_NAMES[c.role],
        "basis": c.basis,
        "container": masters.containers[c.container_code].name,
        "kind": c.kind,
        "quantity": c.quantity,
        "rate_paise": c.rate_paise,
        "amount_paise": c.amount_paise,
        "posted": True,
    }


def day_view(db: Session, day: date) -> dict:
    masters = load_masters(db)
    lock = db.get(DayLock, day)
    signoffs = {
        s.site_code: s
        for s in db.scalars(select(SiteSignoff).where(SiteSignoff.business_date == day))
    }
    if lock:
        gates, charges, blockers = lock.snapshot["gates"], lock.snapshot["charges"], []
        site_waits: dict[str, list[str]] = {}
        balanced = True
    else:
        result = eng.reconcile(
            masters, facts_for(db, masters, day), settings.milkmaster_boundary_confirmed
        )
        gates, charges = gates_json(result.gates), charges_json(db, masters, day)
        rates = dict(db.execute(select(Container.code, Container.deduction_paise)).all())
        for c in result.charges:
            if c.site not in signoffs:
                rate = rates[c.container] if c.kind == "shortage" else 0
                charges.append(
                    {
                        "date": day.isoformat(),
                        "site": c.site,
                        "person_id": c.person,
                        "person": masters.people[c.person],
                        "role": ops.ROLE_NAMES[c.role],
                        "basis": c.basis,
                        "container": masters.containers[c.container].name,
                        "kind": c.kind,
                        "quantity": c.quantity,
                        "rate_paise": rate,
                        "amount_paise": rate * c.quantity,
                        "posted": False,
                    }
                )
        blockers = lock_blockers(db, masters, result, day)
        balanced = result.balanced
        site_waits = {
            site: [f"{x.label}: {x.note}" for x in site_blockers(result, site, masters.plant)]
            for site in (masters.plant, *masters.hubs)
        }
    return {
        "date": day.isoformat(),
        "gates": gates,
        "charges": charges,
        "balanced": balanced,
        "blockers": blockers,
        "sites": [
            {
                "code": site,
                "name": name,
                "reconciliation_id": reconciliation_id(day, site),
                "signed_by": masters.people[signoffs[site].signed_by] if site in signoffs else None,
                "signed_at": _iso(signoffs[site].signed_at) if site in signoffs else None,
                "waiting": site_waits.get(site, []),
            }
            for site, name in ((masters.plant, "Plant"), *masters.hubs.items())
        ],
        "lock": lock
        and {
            "by": masters.people[lock.locked_by],
            "at": _iso(lock.locked_at),
            "seal": lock.seal,
            "intact": seal_is_intact(db, lock),
        },
    }


def _iso(value: datetime) -> str:
    """Always UTC, whatever zone the database session uses. SQLite drops the zone."""
    return (value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def month_view(db: Session, first: date, person_id: str | None = None) -> list[dict]:
    """Posted shortages per person for a month, with the score penalty."""
    masters = load_masters(db)
    following = date(first.year + first.month // 12, first.month % 12 + 1, 1)
    query = select(Charge).where(Charge.business_date >= first, Charge.business_date < following)
    if person_id:
        query = query.where(Charge.person_id == person_id)
    rows: dict[tuple[str, str], dict] = {}
    for c in db.scalars(query):
        row = rows.setdefault(
            (c.person_id, c.role),
            {
                "person": masters.people[c.person_id],
                "role": ops.ROLE_NAMES[c.role],
                "role_code": c.role,
                "bottles_short": 0,
                "crates_short": 0,
                "proven_broken": 0,
                "amount_paise": 0,
            },
        )
        if c.kind == "proven_breakage":
            row["proven_broken"] += c.quantity
        elif masters.containers[c.container_code].kind == "crate":
            row["crates_short"] += c.quantity
        else:
            row["bottles_short"] += c.quantity
        row["amount_paise"] += c.amount_paise
    for row in rows.values():
        # The tiers are written for the delivery person and the hub incharge. No tier
        # is confirmed for the plant, so none is made up here.
        row["penalty"] = (
            None
            if row.pop("role_code") == ops.SUPERVISOR
            else eng.score_penalty(row["bottles_short"] + row["proven_broken"])
        )
    return sorted(rows.values(), key=lambda r: (-r["bottles_short"], r["person"]))
