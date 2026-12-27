"""The write gateway: roles, duplicates, retries, reversals, sign-off and locking."""

import threading
import uuid
from datetime import date, timedelta

import pytest
from conftest import DAY
from sqlalchemy import func, select, text
from sqlalchemy.exc import DatabaseError

from dayclose import service
from dayclose.config import settings
from dayclose.models import Charge, DayLock, OperationEvent, Person
from dayclose.seed import ISSUES, LOADED, LOADS, record_finished_day
from dayclose.service import Refused

DRAW = {"lot": "L1", "litres": "50"}


def dispatch(send):
    assert send("packer", "dispatch", trip="V", loaded=LOADED, loads=LOADS).status == "applied"


def receipt(load, **changes):
    return {
        "trip": "V",
        "hub": load["hub"],
        "products": load["products"],
        "crates": load["crates"],
    } | changes


def test_retry_returns_the_first_result_and_writes_nothing(db, send):
    key = str(uuid.uuid4())
    first = send("plant", "milk_draw", key=key, **DRAW)
    again = send("plant", "milk_draw", key=key, **DRAW)
    assert first.id == again.id
    assert db.scalar(select(func.count()).select_from(OperationEvent)) == 1


def test_key_cannot_be_reused_for_a_different_entry(send):
    key = str(uuid.uuid4())
    send("plant", "milk_draw", key=key, **DRAW)
    with pytest.raises(Refused, match="different entry"):
        send("plant", "milk_draw", key=key, lot="L1", litres="51")


def test_same_entry_twice_is_refused_and_journaled(send):
    assert send("plant", "milk_draw", **DRAW).status == "applied"
    second = send("plant", "milk_draw", **DRAW)
    assert (second.status, second.http_status) == ("refused", 409)


@pytest.mark.parametrize(
    ("who", "op", "payload"),
    [
        ("packer", "milk_draw", DRAW),
        ("driver", "dispatch", {}),
        ("east", "wash", {}),
        ("dp1", "route_return", {}),
        ("head", "opening_balance", {}),
        ("east", "explain", {}),
    ],
)
def test_wrong_role_is_refused(send, who, op, payload):
    event = send(who, op, **payload)
    assert (event.status, event.http_status) == ("refused", 403)


def test_hub_incharge_cannot_act_for_the_other_hub(send):
    dispatch(send)
    send("driver", "dispatch_confirm", trip="V")
    event = send("west", "hub_receipt", **receipt(LOADS[0]))
    assert event.http_status == 403 and "not assigned to this site" in event.reason


@pytest.mark.parametrize("litres", ["0", "-5", "1.2345", "abc"])
def test_bad_quantities_are_refused(send, litres):
    assert send("plant", "milk_draw", lot="L1", litres=litres).http_status == 422


def test_future_dates_and_unknown_codes_are_refused(send):
    later = settings.today() + timedelta(days=1)
    assert send("plant", "milk_draw", day=later, **DRAW).http_status == 422
    assert "products list" in send("packer", "packaging", lot="L", product="NOPE", units=1).reason


def test_van_split_has_to_match_what_was_loaded(send):
    event = send("packer", "dispatch", trip="V", loaded=LOADED | {"COW-500": 101}, loads=LOADS)
    assert event.reason == "the hub split for COW-500 is 100, but 101 were loaded"


def test_receipt_follows_dispatch_in_order(send):
    assert "no challan" in send("east", "hub_receipt", **receipt(LOADS[0])).reason
    dispatch(send)
    assert "driver has not confirmed" in send("east", "hub_receipt", **receipt(LOADS[0])).reason
    assert send("driver", "dispatch_confirm", trip="V").status == "applied"
    partial = receipt(LOADS[0], products={"COW-500": 45})
    assert "every item" in send("east", "hub_receipt", **partial).reason
    assert send("east", "hub_receipt", **receipt(LOADS[0])).status == "applied"


def test_route_rules(send):
    issue = {"hub": "EAST", "route": "E1", "person": "dp1", "products": {"COW-500": 5}}
    assert "another hub" in send("east", "route_issue", **issue | {"route": "W1"}).reason
    assert "does not deliver" in send("east", "route_issue", **issue | {"person": "dp3"}).reason
    assert send("east", "route_issue", **issue).status == "applied"
    back = {"hub": "EAST", "route": "E1", "person": "dp1"}
    no_proof = {"BOTTLE-500": {"returned": 4, "proven_broken": 1}}
    assert "GPS" in send("east", "route_return", containers=no_proof, **back).reason
    too_many = {"BOTTLE-500": {"returned": 4, "broken": 5}}
    assert (
        "part of the returned" in send("east", "route_return", containers=too_many, **back).reason
    )


def test_reversal_keeps_history_and_allows_a_correct_entry(db, send):
    wrong = send("plant", "milk_draw", **DRAW)
    assert send("packer", "reverse", event_id=wrong.id, reason="Not my entry").http_status == 403
    reason = "Typed the wrong litres"
    assert send("plant", "reverse", event_id=wrong.id, reason=reason).status == "applied"
    assert send("plant", "milk_draw", lot="L1", litres="55").status == "applied"
    assert send("plant", "milk_draw", lot="L1", litres="56").http_status == 409
    assert db.get(OperationEvent, wrong.id).payload["litres"] == "50"


def test_an_entry_with_later_work_is_not_reversible_first(send):
    dispatch(send)
    confirm = send("driver", "dispatch_confirm", trip="V")
    send("east", "hub_receipt", **receipt(LOADS[0]))
    event = send("head", "reverse", event_id=confirm.id, reason="Try to undo the load")
    assert event.reason == "Reverse the hub receipt entry first"


def test_explanation_must_match_the_open_difference(send):
    dispatch(send)
    send("driver", "dispatch_confirm", trip="V")
    short = LOADS[0]["products"] | {"COW-500": 44}
    send("east", "hub_receipt", **receipt(LOADS[0], products=short))
    line = {"line": "G5:V:EAST:COW-500", "reason": "Broke while unloading"}
    assert "difference is 1" in send("head", "explain", quantity="2", **line).reason
    assert send("head", "explain", quantity="1", **line).status == "applied"
    assert send("head", "explain", quantity="1", **line).http_status == 409


def test_rate_is_locked_into_the_entry(send):
    entry = {
        "vendor": "V03",
        "shift": "morning",
        "litres": "5",
        "slip_litres": "5",
        "collected_at": "07:00",
    }
    event = send("plant", "milk_collection", **entry)
    assert event.payload["rate_on_file"] is False  # Fat-SNF vendor with no readings
    event = send(
        "plant",
        "milk_collection",
        **entry | {"shift": "evening", "collected_at": "19:30"},
        fat="4",
        snf="8.5",
    )
    assert event.payload["rate_on_file"] and event.payload["rate_paise"] == 100
    assert event.payload["on_time"] is False


def test_write_switch(send, monkeypatch):
    monkeypatch.setattr(service, "settings", type(settings)(writes_enabled=False))
    assert send("plant", "milk_draw", **DRAW).http_status == 503


# --- A whole day --------------------------------------------------------------


@pytest.fixture
def finished(db):
    record_finished_day(db, DAY)
    return db


def test_finished_day_posts_each_loss_once(finished):
    posted = {
        (c.person_id, c.kind, c.quantity, c.amount_paise) for c in finished.scalars(select(Charge))
    }
    assert posted == {
        ("dp1", "shortage", 2, 2000),
        ("dp3", "proven_breakage", 1, 0),
        ("east", "shortage", 1, 1000),
    }
    view = service.day_view(finished, DAY)
    status = {g["code"]: g["status"] for g in view["gates"]}
    assert status["G8"] == status["G11"] == "accounted" and status["G7"] == "pending"
    assert view["lock"]["intact"] and view["blockers"] == []


def test_monthly_penalty(finished):
    rows = {r["person"]: r for r in service.month_view(finished, date(2026, 12, 1))}
    assert rows["Karan Das"]["penalty"] == -2 and rows["Neha Paul"]["penalty"] == -2
    assert rows["Neha Paul"]["amount_paise"] == 0


def test_locked_day_refuses_entries_and_carries_balances(finished, send):
    assert "locked" in send("plant", "milk_draw", **DRAW).reason
    before = send("plant", "milk_draw", day=DAY - timedelta(days=1), **DRAW)
    assert before.http_status == 409
    lock = finished.get(DayLock, DAY)
    assert ["EAST", "BOTTLE-500", 100] in lock.balances["hub_containers"]
    assert lock.balances["customer_held"]["BOTTLE-500"] == 301


def test_seal_notices_a_change_made_behind_the_app(finished):
    lock = finished.get(DayLock, DAY)
    assert service.seal_is_intact(finished, lock)
    # Someone with full database access switches the guard off and edits a charge.
    if finished.get_bind().dialect.name == "postgresql":
        finished.execute(text("ALTER TABLE charges DISABLE TRIGGER USER"))
    else:
        finished.execute(text("DROP TRIGGER charges_no_update"))
    finished.execute(text("UPDATE charges SET quantity = 1 WHERE person_id = 'dp1'"))
    finished.expire_all()
    assert not service.seal_is_intact(finished, lock)


def test_days_are_locked_in_order(finished, send):
    second, third = DAY + timedelta(days=1), DAY + timedelta(days=2)
    send("plant", "milk_draw", day=second, **DRAW)
    send("plant", "milk_draw", day=third, **DRAW)
    assert "02 Dec 2026 has to be locked first" in service.day_view(finished, third)["blockers"][0]


def test_signing_needs_a_complete_day_and_the_right_person(db, send):
    east = db.get(Person, "east")
    with pytest.raises(Refused, match="Not ready to sign"):
        service.sign_site(db, east, DAY, "EAST")
    with pytest.raises(Refused, match="in charge of this site"):
        service.sign_site(db, east, DAY, "WEST")
    with pytest.raises(Refused, match="Only the founder"):
        service.lock_the_day(db, db.get(Person, "head"), DAY)


def test_signed_hub_is_frozen_but_transit_can_still_be_explained(db, send):
    dispatch(send)
    send("driver", "dispatch_confirm", trip="V")
    short = LOADS[0]["products"] | {"COW-500": 44}
    send("east", "hub_receipt", **receipt(LOADS[0], products=short))
    send(
        "east",
        "hub_count",
        hub="EAST",
        containers={"BOTTLE-500": 74, "BOTTLE-1L": 20, "CRATE-20": 5},
    )
    service.sign_site(db, db.get(Person, "east"), DAY, "EAST")
    who, hub, route, person, products = ISSUES[0]
    late = send(who, "route_issue", hub=hub, route=route, person=person, products=products)
    assert "already signed" in late.reason
    extra = {
        "trip": "V2",
        "loaded": {"COW-500": 1},
        "loads": [{"hub": "EAST", "products": {"COW-500": 1}}],
    }
    assert "already signed" in send("packer", "dispatch", **extra).reason
    assert (
        send(
            "head",
            "explain",
            line="G5:V:EAST:COW-500",
            quantity="1",
            reason="Broke while unloading",
        ).status
        == "applied"
    )


@pytest.mark.parametrize("table", ["operation_events", "site_signoffs", "charges", "day_locks"])
@pytest.mark.parametrize("action", ["UPDATE {} SET business_date = '2020-01-01'", "DELETE FROM {}"])
def test_database_refuses_changes_to_history(finished, table, action):
    with pytest.raises(DatabaseError, match="append-only"):
        finished.execute(text(action.format(table)))
    finished.rollback()


# --- Two people at once -------------------------------------------------------


def _race(factory, calls):
    barrier, results = threading.Barrier(len(calls)), []

    def run(key, payload):
        with factory() as session:
            actor = session.get(Person, "plant")
            session.rollback()
            barrier.wait()
            out = service.submit(session, actor, key, "milk_draw", DAY, payload)
            results.append((out.event.id, out.event.status, out.replayed))

    threads = [threading.Thread(target=run, args=c) for c in calls]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == len(calls), "a writer crashed"
    return results


def test_same_retry_arriving_many_times_at_once_records_once(factory, db):
    db.commit()
    key = str(uuid.uuid4())
    results = _race(factory, [(key, DRAW)] * 12)
    assert len({r[0] for r in results}) == 1
    assert sum(not r[2] for r in results) == 1


def test_competing_entries_let_exactly_one_through(factory, db):
    db.commit()
    results = _race(factory, [(str(uuid.uuid4()), DRAW) for _ in range(12)])
    assert sorted(r[1] for r in results) == ["applied"] + ["refused"] * 11
