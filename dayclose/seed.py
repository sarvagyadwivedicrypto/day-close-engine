"""Made-up demo data.

Every name, rate, count and yield here is invented. Nothing comes from a real
workbook. All entries go through the normal write gateway, so the demo is also a
rehearsal of the rules.
"""

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import (
    Container,
    Person,
    Product,
    RecipeStandard,
    RoleAssignment,
    Route,
    Site,
    Vendor,
    VendorRate,
)
from .security import hash_pin
from .service import lock_the_day, sign_site, submit

DEMO_PIN = "2468"  # demo only; demo people exist only when you run `seed`

PEOPLE = [
    ("founder", "Demo Founder", [("founder", None)]),
    ("head", "Meera Joshi", [("head_of_distribution", None)]),
    ("east", "Ravi Sinha", [("hub_incharge", "EAST")]),
    ("west", "Pooja Verma", [("hub_incharge", "WEST")]),
    ("plant", "Suresh Rao", [("plant_supervisor", "PLANT")]),
    ("packer", "Anita Devi", [("packaging_operator", "PLANT")]),
    # One person, two roles, two rows.
    ("driver", "Imran Ali", [("van_driver", None), ("dispatch_coordinator", None)]),
    ("dp1", "Karan Das", [("delivery_person", "EAST")]),
    ("dp2", "Vikas Roy", [("delivery_person", "EAST")]),
    ("dp3", "Neha Paul", [("delivery_person", "WEST")]),
    ("dp4", "Arjun Sen", [("delivery_person", "WEST")]),
]


def seed_masters(db: Session) -> None:
    db.add_all(
        [
            Site(code="PLANT", name="Plant", kind="plant"),
            Site(code="EAST", name="East Hub", kind="hub"),
            Site(code="WEST", name="West Hub", kind="hub"),
        ]
    )
    db.add_all(
        [
            Container(code="BOTTLE-500", name="500 ml bottle", kind="bottle", deduction_paise=1000),
            Container(code="BOTTLE-1L", name="1 L bottle", kind="bottle", deduction_paise=1500),
            Container(code="CRATE-20", name="Crate of 20", kind="crate", deduction_paise=0),
        ]
    )
    db.flush()
    db.add_all(
        [
            Product(
                code="COW-500",
                name="Cow milk 500 ml",
                unit="bottles",
                litres_per_unit=Decimal("0.5"),
                container_code="BOTTLE-500",
            ),
            Product(
                code="A2-500",
                name="A2 milk 500 ml",
                unit="bottles",
                litres_per_unit=Decimal("0.5"),
                container_code="BOTTLE-500",
            ),
            Product(
                code="COW-1L",
                name="Cow milk 1 L",
                unit="bottles",
                litres_per_unit=Decimal("1"),
                container_code="BOTTLE-1L",
            ),
            Product(code="PANEER", name="Malai paneer", unit="kg"),
        ]
    )
    db.add_all(
        [
            Route(code="E1", name="East route 1", hub_code="EAST"),
            Route(code="E2", name="East route 2", hub_code="EAST"),
            Route(code="W1", name="West route 1", hub_code="WEST"),
            Route(code="W2", name="West route 2", hub_code="WEST"),
        ]
    )
    db.add_all(
        [
            Vendor(code="V01", name="Own farm", pricing_mode="fixed"),
            Vendor(code="V02", name="Centre A", pricing_mode="fixed"),
            Vendor(code="V03", name="Farmer B", pricing_mode="fat_snf"),
        ]
    )
    db.flush()
    db.add(
        RecipeStandard(product_code="PANEER", min_yield=Decimal("0.14"), max_yield=Decimal("0.18"))
    )
    start = date(2026, 1, 1)
    db.add_all(
        [
            VendorRate(vendor_code="V01", effective_from=start, rate_paise=100),
            VendorRate(vendor_code="V02", effective_from=start, rate_paise=100),
            VendorRate(vendor_code="V03", effective_from=start, rate_paise=100, snf_rate_paise=100),
        ]
    )
    pin = hash_pin(DEMO_PIN)
    for person_id, name, _ in PEOPLE:
        db.add(Person(id=person_id, name=name, pin_hash=pin))
    db.flush()
    for person_id, _, roles in PEOPLE:
        db.add_all([RoleAssignment(person_id=person_id, role=r, site_code=s) for r, s in roles])
    db.commit()


class Recorder:
    """Records entries as a named person and stops if one is refused."""

    def __init__(self, db: Session, day: date):
        self.db, self.day, self.n = db, day, 0

    def __call__(self, who: str, op: str, **payload):
        self.n += 1
        key = f"seed-{self.day.isoformat()}-{self.n:03d}"
        outcome = submit(self.db, self.db.get(Person, who), key, op, self.day, payload)
        if outcome.event.status != "applied":
            raise RuntimeError(f"{op} by {who} was refused: {outcome.event.reason}")
        return outcome.event


def record_plant_morning(rec: Recorder) -> None:
    lot = f"{rec.day:%Y%m%d}-A"
    for vendor, litres in (("V01", "90"), ("V02", "60")):
        rec(
            "plant",
            "milk_collection",
            vendor=vendor,
            shift="morning",
            litres=litres,
            slip_litres=litres,
            collected_at="06:40",
        )
        rec(
            "plant",
            "milk_collection",
            vendor=vendor,
            shift="evening",
            litres="20",
            slip_litres="20",
            collected_at="17:55",
        )
    rec(
        "plant",
        "milk_collection",
        vendor="V03",
        shift="morning",
        litres="30",
        slip_litres="30",
        fat="4.10",
        snf="8.50",
        collected_at="07:10",
    )
    rec("plant", "milk_collection", vendor="V03", shift="evening", purity="no_supply")
    rec("plant", "milk_draw", lot=lot, litres="122")
    rec("packer", "packaging", lot=lot, product="COW-500", units=100)
    rec("packer", "packaging", lot=lot, product="A2-500", units=60)
    rec("packer", "packaging", lot=lot, product="COW-1L", units=40)
    rec("packer", "milk_loss", lot=lot, litres="2", reason="Line flush before bottling")
    rec("packer", "production", lot=lot, product="PANEER", milk_litres="50", output="8")


LOADS = [
    {
        "hub": "EAST",
        "products": {"COW-500": 45, "A2-500": 30, "COW-1L": 20},
        "crates": {"CRATE-20": 5},
    },
    {
        "hub": "WEST",
        "products": {"COW-500": 55, "A2-500": 30, "COW-1L": 20},
        "crates": {"CRATE-20": 6},
    },
]
LOADED = {"COW-500": 100, "A2-500": 60, "COW-1L": 40}
ISSUES = [
    ("east", "EAST", "E1", "dp1", {"COW-500": 25, "A2-500": 15, "COW-1L": 10}),
    ("east", "EAST", "E2", "dp2", {"COW-500": 20, "A2-500": 15, "COW-1L": 10}),
    ("west", "WEST", "W1", "dp3", {"COW-500": 30, "A2-500": 15, "COW-1L": 10}),
    ("west", "WEST", "W2", "dp4", {"COW-500": 25, "A2-500": 15, "COW-1L": 10}),
]


def record_finished_day(db: Session, day: date) -> None:
    """A complete day with small shortages, all charged, signed and locked."""
    rec = Recorder(db, day)
    for hub, half, litre in (("EAST", 120, 50), ("WEST", 130, 50)):
        rec("founder", "opening_balance", container="BOTTLE-500", hub=hub, quantity=half)
        rec("founder", "opening_balance", container="BOTTLE-1L", hub=hub, quantity=litre)
        rec("founder", "opening_balance", container="CRATE-20", hub=hub, quantity=8)
    rec("founder", "opening_balance", container="BOTTLE-500", quantity=300)
    rec("founder", "opening_balance", container="BOTTLE-1L", quantity=90)

    record_plant_morning(rec)
    rec("packer", "dispatch", trip="VAN-1", loaded=LOADED, loads=LOADS)
    rec("driver", "dispatch_confirm", trip="VAN-1")
    for who, load in zip(("east", "west"), LOADS, strict=True):
        rec(
            who,
            "hub_receipt",
            trip="VAN-1",
            hub=load["hub"],
            products=load["products"],
            crates=load["crates"],
        )
    for who, hub, route, person, products in ISSUES:
        rec(who, "route_issue", hub=hub, route=route, person=person, products=products)

    whole = {"returned": 10}
    rec(
        "east",
        "route_return",
        hub="EAST",
        route="E1",
        person="dp1",
        containers={
            "BOTTLE-500": {"returned": 37, "in_exchange": 1, "broken": 1},  # 2 short
            "BOTTLE-1L": whole,
        },
    )
    rec(
        "east",
        "route_return",
        hub="EAST",
        route="E2",
        person="dp2",
        containers={"BOTTLE-500": {"returned": 34, "customer_damaged": 1}, "BOTTLE-1L": whole},
    )
    rec(
        "west",
        "route_return",
        hub="WEST",
        route="W1",
        person="dp3",
        containers={
            "BOTTLE-500": {"returned": 44, "proven_broken": 1, "evidence": "GPS-DEMO-0001"},
            "BOTTLE-1L": whole,
        },
    )
    rec(
        "west",
        "route_return",
        hub="WEST",
        route="W2",
        person="dp4",
        containers={"BOTTLE-500": {"returned": 40}, "BOTTLE-1L": whole},
    )

    back = {
        "EAST": {"BOTTLE-500": 90, "BOTTLE-1L": 20, "CRATE-20": 5},
        "WEST": {"BOTTLE-500": 100, "BOTTLE-1L": 20, "CRATE-20": 6},
    }
    for who, hub in (("east", "EAST"), ("west", "WEST")):
        rec(who, "empties_dispatch", trip="VAN-1R", hub=hub, containers=back[hub])
        rec("plant", "empties_receipt", trip="VAN-1R", from_hub=hub, containers=back[hub])
    rec("plant", "wash", container="BOTTLE-500", washed=188, broken=2)
    rec("plant", "wash", container="BOTTLE-1L", washed=40)
    rec("plant", "wash", container="CRATE-20", washed=11)

    # East holds 120 + 75 - 75 + 71 - 90 = 101 half-litre bottles; one is not there.
    rec(
        "east",
        "hub_count",
        hub="EAST",
        containers={"BOTTLE-500": 100, "BOTTLE-1L": 50, "CRATE-20": 8},
    )
    rec(
        "west",
        "hub_count",
        hub="WEST",
        containers={"BOTTLE-500": 114, "BOTTLE-1L": 50, "CRATE-20": 8},
    )
    for who, site in (("plant", "PLANT"), ("east", "EAST"), ("west", "WEST")):
        sign_site(db, db.get(Person, who), day, site)
    lock_the_day(db, db.get(Person, "founder"), day)


def seed(db: Session, today: date) -> None:
    """Yesterday finished and locked, and this morning's plant work done."""
    if db.scalar(select(Site).limit(1)):
        raise RuntimeError("This database already has data, so the demo was not loaded")
    seed_masters(db)
    record_finished_day(db, today - timedelta(days=1))
    record_plant_morning(Recorder(db, today))
