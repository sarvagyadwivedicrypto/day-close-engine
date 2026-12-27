"""The reconciliation rules, tested without a database."""

from decimal import Decimal as D

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from dayclose import engine as e

M = e.Masters(
    plant="P",
    hubs={"H1": "Hub 1", "H2": "Hub 2"},
    containers={
        "B": e.ContainerInfo("B", "Bottle", "bottle"),
        "C": e.ContainerInfo("C", "Crate", "crate"),
    },
    products={
        "MILK": e.ProductInfo("MILK", "Milk", "bottles", D("0.5"), "B"),
        "PANEER": e.ProductInfo("PANEER", "Paneer", "kg"),
        "GHEE": e.ProductInfo("GHEE", "Ghee", "kg"),
    },
    vendors={"V": "Vendor"},
    standards={"PANEER": (D("0.14"), D("0.18"))},
    people={"d1": "Dev", "d2": "Dee", "h1": "Hema", "h2": "Hari", "p": "Paul", "x": "Head"},
    routes={"R1": "Route 1", "R2": "Route 2"},
    responsible={"H1": "h1", "H2": "h2", "P": "p"},
)


def gate(result, code):
    return next(g for g in result.gates if g.code == code)


def line(result, key):
    return next(x for g in result.gates for x in g.lines if x.key == key)


def loop(**changes):
    """100 bottles out, everything back. Each test disturbs one number."""
    v = (
        dict(
            sent=100,
            received=100,
            issued=100,
            returned=100,
            broken=0,
            in_exchange=0,
            recovered=0,
            customer_damaged=0,
            proven_broken=0,
            back=100,
            back_received=100,
            washed=100,
            wash_broken=0,
            count=50,
            explanations={},
        )
        | changes
    )
    return e.DayFacts(
        opening=e.Balances(hub_containers={("H1", "B"): 50}, customer_held={"B": 200}),
        challans=[e.Challan("T", "H1", {"MILK": v["sent"]}, {}, True, {"MILK": v["received"]}, {})],
        routes=[
            e.RouteDay(
                "H1",
                "R1",
                "d1",
                {"MILK": v["issued"]},
                {
                    "B": e.RouteReturn(
                        v["returned"],
                        v["broken"],
                        v["in_exchange"],
                        v["recovered"],
                        v["customer_damaged"],
                        v["proven_broken"],
                    )
                },
            )
        ],
        empties=[e.EmptiesLoad("R", "H1", {"B": v["back"]}, {"B": v["back_received"]})],
        washed={"B": (v["washed"], v["wash_broken"])},
        counts={"H1": e.HubCount({"B": v["count"]}, {}), "H2": e.HubCount({}, {})},
        explanations=v["explanations"],
    )


def test_a_clean_loop_passes_with_no_charges():
    r = e.reconcile(M, loop())
    assert [gate(r, g).status for g in ("G5–G6", "G8", "G10", "G11")] == [e.PASS] * 4
    assert gate(r, "G9").status == e.NONE  # counted, but no crates in use
    assert r.charges == []


def test_worked_example_from_the_proposal():
    """40 out, 34 back, 3 held for exchange, 1 customer-damaged: charge 2, and the
    hub is not charged for them again."""
    r = e.reconcile(
        M,
        loop(
            sent=40,
            received=40,
            issued=40,
            returned=34,
            in_exchange=3,
            customer_damaged=1,
            back=34,
            back_received=34,
            washed=34,
        ),
    )
    assert [(c.person, c.quantity, c.kind) for c in r.charges] == [("d1", 2, "shortage")]
    assert line(r, "G8:H1:B").status == e.PASS
    assert gate(r, "G11").status == e.ACCOUNTED
    assert r.closing.customer_held["B"] == 203


def test_broken_is_inside_returned_and_never_deducted_twice():
    r = e.reconcile(M, loop(broken=5, washed=95, wash_broken=5))
    assert r.charges == [] and gate(r, "G11").status == e.PASS


def test_proven_breakage_is_recorded_without_a_shortage():
    r = e.reconcile(M, loop(returned=99, proven_broken=1, back=99, back_received=99, washed=99))
    assert [(c.kind, c.quantity) for c in r.charges] == [("proven_breakage", 1)]
    assert gate(r, "G11").status == e.ACCOUNTED


def test_only_the_hub_residual_reaches_the_incharge():
    r = e.reconcile(M, loop(returned=97, back=97, back_received=97, washed=97, count=48))
    assert {(c.person, c.role, c.quantity) for c in r.charges} == {
        ("d1", "delivery_person", 3),
        ("h1", "hub_incharge", 2),
    }


def test_plant_residual_is_charged_to_the_supervisor():
    r = e.reconcile(M, loop(washed=96, wash_broken=1))
    assert [(c.person, c.role, c.quantity) for c in r.charges] == [("p", "plant_supervisor", 3)]


def test_overclaim_is_flagged_not_netted_off():
    r = e.reconcile(M, loop(returned=100, in_exchange=2))
    assert line(r, "G8:R1:d1:B").status == e.OPEN
    assert gate(r, "G11").status == e.OPEN and r.charges == []


def test_transit_loss_stays_open_until_explained_exactly():
    short = dict(received=99, issued=99, returned=99, back=99, back_received=99, washed=99)
    key = "G5:T:H1:MILK"
    r = e.reconcile(M, loop(**short))
    assert gate(r, "G5–G6").status == e.OPEN and gate(r, "G11").status == e.OPEN

    ok = {key: e.Explanation(D(1), "Bottle broke in the van", "x")}
    r = e.reconcile(M, loop(**short, explanations=ok))
    assert gate(r, "G5–G6").status == e.ACCOUNTED and gate(r, "G11").status == e.ACCOUNTED

    stale = {key: e.Explanation(D(2), "Bottles broke in the van", "x")}
    r = e.reconcile(M, loop(**short, explanations=stale))
    assert gate(r, "G5–G6").status == e.OPEN and "no longer applies" in line(r, key).note


def test_shortage_with_nobody_responsible_stays_open():
    masters = e.Masters(**{**M.__dict__, "responsible": {}})
    r = e.reconcile(masters, loop(count=49))
    assert line(r, "G8:H1:B").status == e.OPEN and r.charges == []


def test_missing_entries_are_never_treated_as_zero():
    r = e.reconcile(M, e.DayFacts())
    status = {g.code: g.status for g in r.gates}
    assert not r.balanced
    assert {k for k, v in status.items() if v == e.MISSING} == {
        "G1–G2",
        "G3",
        "G5–G6",
        "G8",
        "G9",
        "G11",
    }
    assert status["G7"] == e.PENDING and status["G4"] == status["G10"] == e.NONE


def test_expected_count_is_not_revealed_before_counting():
    facts = loop()
    facts.counts = {}
    lines = [x for x in gate(e.reconcile(M, facts), "G8").lines if "closing count" in x.label]
    assert lines and all(x.expected is None for x in lines)


def test_crates_follow_the_same_formula_with_no_delivery_person():
    facts = loop()
    facts.opening.hub_containers["H1", "C"] = 5
    facts.challans[0].crates = {"C": 4}
    facts.challans[0].received_crates = {"C": 4}
    facts.empties[0].sent["C"] = facts.empties[0].received["C"] = 4
    facts.washed["C"] = (4, 0)
    facts.counts["H1"].containers["C"] = 4
    r = e.reconcile(M, facts)
    assert [(c.person, c.container, c.quantity) for c in r.charges] == [("h1", "C", 1)]
    assert gate(r, "G11").status == e.ACCOUNTED


def test_g7_is_information_only_until_confirmed():
    facts = loop()
    facts.counts["H1"] = e.HubCount({"B": 50}, {"MILK": 7})
    assert gate(e.reconcile(M, facts), "G7").status == e.PENDING
    assert gate(e.reconcile(M, facts, g7_confirmed=True), "G7").status == e.OPEN


@pytest.mark.parametrize(
    ("entry", "status"),
    [
        (dict(litres=10, slip_litres=10), e.PASS),
        (dict(litres=9, slip_litres=10), e.OPEN),
        (dict(litres=10, slip_litres=10, on_time=False), e.OPEN),
        (dict(litres=10, slip_litres=10, rate_on_file=False), e.OPEN),
        (dict(litres=10, slip_litres=10, rate_on_file=False, purity="rejected"), e.PASS),
        (dict(litres=0, slip_litres=0, purity="no_supply"), e.PASS),
    ],
)
def test_milk_collection(entry, status):
    entry = {"purity": "accepted", **entry}
    entry["litres"], entry["slip_litres"] = D(entry["litres"]), D(entry["slip_litres"])
    facts = e.DayFacts(collections=[e.Collection("V", s, **entry) for s in ("morning", "evening")])
    assert gate(e.reconcile(M, facts), "G1–G2").status == status


def test_packaging_counts_recorded_loss():
    facts = e.DayFacts(draws={"L": D(52)}, packed={"L": {"MILK": 100}}, losses={"L": [(D(2), "x")]})
    assert gate(e.reconcile(M, facts), "G3").status == e.PASS
    facts.losses = {}
    assert line(e.reconcile(M, facts), "G3:L").difference == 2


@pytest.mark.parametrize(
    ("product", "output", "status"),
    [
        ("PANEER", "8", e.PASS),
        ("PANEER", "6", e.OPEN),
        ("PANEER", "10", e.OPEN),
        ("GHEE", "2", e.MISSING),
    ],
)
def test_production_yield(product, output, status):
    facts = e.DayFacts(productions=[e.Production("L", product, D(50), D(output))])
    assert gate(e.reconcile(M, facts), "G4").status == status


@pytest.mark.parametrize(
    ("bottles", "marks"), [(0, 0), (1, -2), (5, -2), (6, -4), (10, -4), (11, -6), (40, -6)]
)
def test_penalty_tiers(bottles, marks):
    assert e.score_penalty(bottles) == marks


n = st.integers(0, 30)


@settings(max_examples=400, deadline=None)
@given(
    data=st.fixed_dictionaries(
        {
            h: st.fixed_dictionaries(
                {
                    k: n
                    for k in (
                        "opening",
                        "sent",
                        "received",
                        "issued",
                        "returned",
                        "in_exchange",
                        "recovered",
                        "customer_damaged",
                        "proven_broken",
                        "back",
                        "back_received",
                        "count",
                    )
                }
            )
            for h in ("H1", "H2")
        }
    )
)
def test_no_bottle_is_lost_or_charged_twice(data):
    """Whatever the numbers, the loss measured from the end points of the loop equals
    the sum of what each stage was found to owe. If any stage double-charged or missed
    a bottle, the two would differ."""
    facts = e.DayFacts(washed={"B": (sum(d["back_received"] for d in data.values()), 0)})
    for hub, route, person in (("H1", "R1", "d1"), ("H2", "R2", "d2")):
        d = data[hub]
        facts.opening.hub_containers[hub, "B"] = d["opening"]
        facts.challans.append(
            e.Challan("T", hub, {"MILK": d["sent"]}, {}, True, {"MILK": d["received"]}, {})
        )
        facts.routes.append(
            e.RouteDay(
                hub,
                route,
                person,
                {"MILK": d["issued"]},
                {
                    "B": e.RouteReturn(
                        d["returned"],
                        0,
                        d["in_exchange"],
                        d["recovered"],
                        d["customer_damaged"],
                        d["proven_broken"],
                    )
                },
            )
        )
        facts.empties.append(e.EmptiesLoad("R", hub, {"B": d["back"]}, {"B": d["back_received"]}))
        facts.counts[hub] = e.HubCount({"B": d["count"]}, {})

    first = e.reconcile(M, facts)
    open_lines = [
        x
        for g in first.gates
        if g.code != "G11"
        for x in g.lines
        if x.status == e.OPEN and x.key.startswith(("G5", "G8", "G10"))
    ]
    unexplained = sum((x.difference for x in open_lines), D(0))
    circle = [x for x in gate(first, "G11").lines if x.key == "G11:B"]
    assert (circle[0].difference if circle else 0) == unexplained

    # Explaining every open line must bring the whole circle to zero.
    facts.explanations = {
        x.key: e.Explanation(x.difference, "Checked and accepted", "x") for x in open_lines
    }
    assert gate(e.reconcile(M, facts), "G11").status != e.OPEN
