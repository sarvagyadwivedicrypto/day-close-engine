"""Turns the journal into the facts the engine works on."""

from collections.abc import Iterable
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from . import engine as eng
from .models import (
    Container,
    DayLock,
    OperationEvent,
    Person,
    Product,
    RecipeStandard,
    RoleAssignment,
    Route,
    Site,
    Vendor,
)


def load_masters(db: Session) -> eng.Masters:
    sites = list(db.scalars(select(Site).order_by(Site.code)))
    plant = next(s.code for s in sites if s.kind == "plant")
    responsible: dict[str, str] = {}
    assigned = db.execute(
        select(RoleAssignment.site_code, RoleAssignment.person_id)
        .join(Person, Person.id == RoleAssignment.person_id)
        .where(Person.active, RoleAssignment.role.in_(("hub_incharge", "plant_supervisor")))
        .order_by(RoleAssignment.id)
    )
    for site, person in assigned:
        if site:
            responsible.setdefault(site, person)
    return eng.Masters(
        plant=plant,
        hubs={s.code: s.name for s in sites if s.kind == "hub"},
        containers={
            c.code: eng.ContainerInfo(c.code, c.name, c.kind)
            for c in db.scalars(select(Container).order_by(Container.kind, Container.code))
        },
        products={
            p.code: eng.ProductInfo(p.code, p.name, p.unit, p.litres_per_unit, p.container_code)
            for p in db.scalars(select(Product).order_by(Product.code))
        },
        vendors={
            v.code: v.name
            for v in db.scalars(select(Vendor).where(Vendor.active).order_by(Vendor.code))
        },
        standards={
            r.product_code: (r.min_yield, r.max_yield) for r in db.scalars(select(RecipeStandard))
        },
        people=dict(db.execute(select(Person.id, Person.name)).all()),
        routes=dict(db.execute(select(Route.code, Route.name)).all()),
        responsible=responsible,
    )


def standing_events(db: Session, start: date | None, end: date) -> list[OperationEvent]:
    """Applied entries after `start`, up to `end`, leaving out reversed ones."""
    reversal = aliased(OperationEvent)
    query = (
        select(OperationEvent)
        .outerjoin(reversal, reversal.reverses_id == OperationEvent.id)
        .where(
            OperationEvent.status == "applied",
            OperationEvent.op != "reverse",
            OperationEvent.business_date <= end,
            reversal.id.is_(None),
        )
        .order_by(OperationEvent.id)
    )
    if start:
        query = query.where(OperationEvent.business_date > start)
    return list(db.scalars(query))


def build_facts(
    masters: eng.Masters, events: Iterable[OperationEvent], opening: eng.Balances
) -> eng.DayFacts:
    facts = eng.DayFacts(
        opening=eng.Balances(
            dict(opening.hub_containers), dict(opening.hub_products), dict(opening.customer_held)
        )
    )
    challans: dict[tuple[str, str], eng.Challan] = {}
    routes: dict[tuple[str, str], eng.RouteDay] = {}
    empties: dict[tuple[str, str], eng.EmptiesLoad] = {}

    for event in events:
        p = event.payload
        match event.op:
            case "opening_balance":
                if p["hub"]:
                    facts.opening.hub_containers[p["hub"], p["container"]] = p["quantity"]
                else:
                    facts.opening.customer_held[p["container"]] = p["quantity"]
            case "milk_collection":
                facts.collections.append(
                    eng.Collection(
                        p["vendor"],
                        p["shift"],
                        Decimal(p["litres"]),
                        Decimal(p["slip_litres"]),
                        p["purity"],
                        p["on_time"],
                        p["rate_on_file"],
                    )
                )
            case "milk_draw":
                facts.draws[p["lot"]] = Decimal(p["litres"])
            case "packaging":
                facts.packed.setdefault(p["lot"], {})[p["product"]] = p["units"]
            case "milk_loss":
                facts.losses.setdefault(p["lot"], []).append((Decimal(p["litres"]), p["reason"]))
            case "production":
                facts.productions.append(
                    eng.Production(
                        p["lot"], p["product"], Decimal(p["milk_litres"]), Decimal(p["output"])
                    )
                )
            case "dispatch":
                for load in p["loads"]:
                    challans[p["trip"], load["hub"]] = eng.Challan(
                        p["trip"], load["hub"], load["products"], load["crates"]
                    )
            case "dispatch_confirm":
                for (trip, _), challan in challans.items():
                    if trip == p["trip"]:
                        challan.dispatched = True
            case "hub_receipt":
                challan = challans[p["trip"], p["hub"]]
                challan.received_products = p["products"]
                challan.received_crates = p["crates"]
            case "route_issue":
                routes[p["route"], p["person"]] = eng.RouteDay(
                    p["hub"], p["route"], p["person"], p["products"]
                )
            case "route_return":
                route = routes[p["route"], p["person"]]
                route.returns = {
                    code: eng.RouteReturn(**{k: v for k, v in line.items() if k != "evidence"})
                    for code, line in p["containers"].items()
                }
                route.undelivered = p["undelivered"]
            case "empties_dispatch":
                empties[p["trip"], p["hub"]] = eng.EmptiesLoad(p["trip"], p["hub"], p["containers"])
            case "empties_receipt":
                empties[p["trip"], p["from_hub"]].received = p["containers"]
            case "wash":
                facts.washed[p["container"]] = (p["washed"], p["broken"])
            case "hub_count":
                facts.counts[p["hub"]] = eng.HubCount(p["containers"], p["products"])
            case "explain":
                facts.explanations[p["line"]] = eng.Explanation(
                    Decimal(p["quantity"]), p["reason"], event.actor_id
                )
    facts.challans = list(challans.values())
    facts.routes = list(routes.values())
    facts.empties = list(empties.values())
    return facts


def facts_for(db: Session, masters: eng.Masters, day: date) -> eng.DayFacts:
    """Facts for one day, with opening balances carried from the last locked day.

    Days after that lock are replayed, so an open yesterday still feeds today.
    """
    last = db.scalar(
        select(DayLock)
        .where(DayLock.business_date < day)
        .order_by(DayLock.business_date.desc())
        .limit(1)
    )
    opening = balances_from_json(last.balances) if last else eng.Balances()
    by_day: dict[date, list[OperationEvent]] = {}
    for event in standing_events(db, last.business_date if last else None, day):
        by_day.setdefault(event.business_date, []).append(event)
    today = by_day.pop(day, [])
    for earlier in sorted(by_day):
        facts = build_facts(masters, by_day[earlier], opening)
        opening = eng.reconcile(masters, facts).closing
    return build_facts(masters, today, opening)


def balances_to_json(b: eng.Balances) -> dict:
    return {
        "hub_containers": [[h, c, n] for (h, c), n in sorted(b.hub_containers.items())],
        "hub_products": [[h, p, n] for (h, p), n in sorted(b.hub_products.items())],
        "customer_held": dict(sorted(b.customer_held.items())),
    }


def balances_from_json(raw: dict) -> eng.Balances:
    return eng.Balances(
        {(h, c): n for h, c, n in raw["hub_containers"]},
        {(h, p): n for h, p, n in raw["hub_products"]},
        dict(raw["customer_held"]),
    )
