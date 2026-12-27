"""The reconciliation engine.

Pure functions only: facts for one business day go in, gate results and charges
come out. Nothing here reads the clock, the database or the network, so every
rule can be tested on its own.

The one rule behind everything: unexplained difference = zero.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

ZERO = Decimal(0)

PASS = "pass"  # noqa: S105  nothing to explain
ACCOUNTED = "accounted"  # a difference exists, and it is charged or explained
OPEN = "open"  # a difference nobody has answered for
MISSING = "missing"  # an entry is still to come
PENDING = "pending"  # the business rule itself is not confirmed
NONE = "none"  # nothing of this kind happened today

SEVERITY = [NONE, PASS, ACCOUNTED, PENDING, MISSING, OPEN]
BLOCKING = {MISSING, OPEN}

GATES = [
    ("G1–G2", "Milk collected matches vendor records and pricing, on time"),
    ("G3", "Litres packed equal milk drawn from pasteurisation"),
    ("G4", "Production yield matches recipe standards"),
    ("G5–G6", "Challan sent equals hub received, per product"),
    ("G7", "Hub product receiving and closing balance"),
    ("G8", "Bottles: hub closing balance reconciles"),
    ("G9", "Crates: same formula, per crate type"),
    ("G10", "Plant wash: received back equals washed plus broken"),
    ("G11", "Full circle: sent equals returned plus still-out, the true loss"),
]


# --- What the engine is given -------------------------------------------------


@dataclass(frozen=True)
class ContainerInfo:
    code: str
    name: str
    kind: str  # bottle | crate


@dataclass(frozen=True)
class ProductInfo:
    code: str
    name: str
    unit: str
    litres: Decimal | None = None
    container: str | None = None


@dataclass(frozen=True)
class Masters:
    plant: str
    hubs: dict[str, str]
    containers: dict[str, ContainerInfo]
    products: dict[str, ProductInfo]
    vendors: dict[str, str]
    standards: dict[str, tuple[Decimal, Decimal]]
    people: dict[str, str]
    routes: dict[str, str]
    # Who answers for a shortage left at a site: {site: person_id}
    responsible: dict[str, str]


@dataclass(frozen=True)
class Collection:
    vendor: str
    shift: str
    litres: Decimal
    slip_litres: Decimal
    purity: str  # accepted | rejected | no_supply
    on_time: bool = True
    rate_on_file: bool = True


@dataclass(frozen=True)
class Production:
    lot: str
    product: str
    milk_litres: Decimal
    output: Decimal


@dataclass
class Challan:
    trip: str
    hub: str
    products: dict[str, int]
    crates: dict[str, int]
    dispatched: bool = False
    received_products: dict[str, int] | None = None
    received_crates: dict[str, int] | None = None


@dataclass(frozen=True)
class RouteReturn:
    """What came back, per container. `broken` is part of `returned`, never extra."""

    returned: int
    broken: int = 0
    in_exchange: int = 0
    recovered: int = 0  # bottles left on an earlier day, collected today
    customer_damaged: int = 0
    proven_broken: int = 0


@dataclass
class RouteDay:
    hub: str
    route: str
    person: str
    issued: dict[str, int]  # product -> units
    returns: dict[str, RouteReturn] | None = None  # container -> counts
    undelivered: dict[str, int] = field(default_factory=dict)


@dataclass
class EmptiesLoad:
    trip: str
    hub: str
    sent: dict[str, int]
    received: dict[str, int] | None = None


@dataclass(frozen=True)
class HubCount:
    containers: dict[str, int]
    products: dict[str, int]


@dataclass(frozen=True)
class Explanation:
    quantity: Decimal
    reason: str
    by: str


@dataclass
class Balances:
    """Where every container stood when the previous day closed."""

    hub_containers: dict[tuple[str, str], int] = field(default_factory=dict)
    hub_products: dict[tuple[str, str], int] = field(default_factory=dict)
    customer_held: dict[str, int] = field(default_factory=dict)


@dataclass
class DayFacts:
    opening: Balances = field(default_factory=Balances)
    collections: list[Collection] = field(default_factory=list)
    draws: dict[str, Decimal] = field(default_factory=dict)
    packed: dict[str, dict[str, int]] = field(default_factory=dict)
    losses: dict[str, list[tuple[Decimal, str]]] = field(default_factory=dict)
    productions: list[Production] = field(default_factory=list)
    challans: list[Challan] = field(default_factory=list)
    routes: list[RouteDay] = field(default_factory=list)
    empties: list[EmptiesLoad] = field(default_factory=list)
    washed: dict[str, tuple[int, int]] = field(default_factory=dict)  # (washed, broken)
    counts: dict[str, HubCount] = field(default_factory=dict)
    explanations: dict[str, Explanation] = field(default_factory=dict)


# --- What the engine returns --------------------------------------------------


@dataclass
class Line:
    key: str
    site: str | None
    label: str
    status: str
    expected: Decimal | None = None
    actual: Decimal | None = None
    difference: Decimal = ZERO
    unit: str = ""
    note: str = ""
    explainable: bool = False
    in_transit: bool = False  # lost between two sites, so neither site's fault alone


@dataclass
class Gate:
    code: str
    title: str
    status: str
    lines: list[Line]


@dataclass(frozen=True)
class ChargeLine:
    site: str
    person: str
    role: str
    container: str
    kind: str  # shortage | proven_breakage
    basis: str
    quantity: int


@dataclass
class DayResult:
    gates: list[Gate]
    charges: list[ChargeLine]
    closing: Balances

    @property
    def balanced(self) -> bool:
        return not any(g.status in BLOCKING for g in self.gates)


# --- The gates ----------------------------------------------------------------


class _Day:
    def __init__(self, masters: Masters, facts: DayFacts, g7_confirmed: bool):
        self.m, self.f, self.g7_confirmed = masters, facts, g7_confirmed
        self.charges: list[ChargeLine] = []
        self.explained_transit: dict[str, int] = defaultdict(int)
        self.explained_overclaim: dict[str, int] = defaultdict(int)

    def _explain(self, line: Line) -> Line:
        """An open line becomes accounted only if the explanation covers it exactly."""
        line.explainable = True
        found = self.f.explanations.get(line.key)
        if found is None:
            return line
        if found.quantity == line.difference:
            line.status = ACCOUNTED
            line.note = f"Explained by {self.m.people.get(found.by, found.by)}: {found.reason}"
        else:
            line.note = (
                f"{line.note}. The earlier explanation covered {_n(found.quantity)}, "
                "so it no longer applies"
            )
        return line

    def _compare(self, key, site, label, expected, actual, unit, note, **extra) -> Line:
        difference = Decimal(expected) - Decimal(actual)
        line = Line(
            key,
            site,
            label,
            PASS if difference == 0 else OPEN,
            Decimal(expected),
            Decimal(actual),
            difference,
            unit,
            **extra,
        )
        if difference:
            line.note = note
            self._explain(line)
        return line

    # G1–G2
    def milk_collected(self) -> list[Line]:
        plant, lines = self.m.plant, []
        entries = {(c.vendor, c.shift): c for c in self.f.collections}
        for vendor, name in self.m.vendors.items():
            for shift in ("morning", "evening"):
                key, label = f"G1:{vendor}:{shift}", f"{name}, {shift}"
                entry = entries.pop((vendor, shift), None)
                if entry is None:
                    lines.append(
                        Line(key, plant, label, MISSING, note="No collection or no-supply entry")
                    )
                    continue
                line = self._compare(
                    f"{key}:quantity",
                    plant,
                    label,
                    entry.slip_litres,
                    entry.litres,
                    "L",
                    "Measured litres do not match the vendor slip",
                )
                if entry.purity == "no_supply":
                    line.note = "No supply recorded"
                elif entry.purity == "rejected" and not line.note:
                    line.note = "Rejected milk, not payable"
                lines.append(line)
                if entry.purity == "accepted" and not entry.rate_on_file:
                    lines.append(self._flag(f"{key}:rate", f"{label}: rate", "No usable rate"))
                if entry.purity != "no_supply" and not entry.on_time:
                    lines.append(
                        self._flag(f"G2:{vendor}:{shift}:time", f"{label}: time", "Collected late")
                    )
        return lines

    def _flag(self, key: str, label: str, note: str) -> Line:
        line = Line(key, self.m.plant, label, OPEN, difference=Decimal(1), unit="entry", note=note)
        return self._explain(line)

    # G3
    def litres_packed(self) -> list[Line]:
        lines = []
        for lot in sorted({*self.f.draws, *self.f.packed, *self.f.losses}):
            packed = sum(
                (self.m.products[p].litres or ZERO) * units
                for p, units in self.f.packed.get(lot, {}).items()
            )
            lost = sum((litres for litres, _ in self.f.losses.get(lot, [])), ZERO)
            line = self._compare(
                f"G3:{lot}",
                self.m.plant,
                f"Lot {lot}",
                self.f.draws.get(lot, ZERO),
                packed + lost,
                "L",
                "Milk drawn does not equal milk packed plus recorded loss",
            )
            if lost and line.status == PASS:
                line.note = f"Includes {_n(lost)} L of recorded loss"
            lines.append(line)
        return lines or [
            Line("G3", self.m.plant, "Packaging", MISSING, note="No milk drawn or packed yet")
        ]

    # G4
    def production_yield(self) -> list[Line]:
        lines = []
        for p in self.f.productions:
            product = self.m.products[p.product]
            key, label = f"G4:{p.lot}:{p.product}", f"{product.name}, lot {p.lot}"
            standard = self.m.standards.get(p.product)
            if standard is None:
                lines.append(
                    Line(key, self.m.plant, label, MISSING, note="No recipe standard is loaded")
                )
                continue
            low, high = (bound * p.milk_litres for bound in standard)
            # Compare with the nearest acceptable output, so inside the band is a match.
            nearest = min(max(p.output, low), high)
            line = self._compare(
                key,
                self.m.plant,
                label,
                nearest,
                p.output,
                product.unit,
                f"Outside the standard of {_n(low)} to {_n(high)} {product.unit}",
            )
            if line.status == PASS:
                line.note = f"Standard is {_n(low)} to {_n(high)} {product.unit}"
            lines.append(line)
        return lines or [Line("G4", self.m.plant, "Production", NONE, note="No production today")]

    # G5–G6
    def challans(self) -> list[Line]:
        lines = []
        for c in self.f.challans:
            hub, key = self.m.hubs[c.hub], f"G5:{c.trip}:{c.hub}"
            if not c.dispatched or c.received_products is None:
                waiting = "hub to confirm receipt" if c.dispatched else "driver to confirm the load"
                lines.append(
                    Line(
                        key,
                        c.hub,
                        f"Trip {c.trip} to {hub}",
                        MISSING,
                        note=f"Waiting for {waiting}",
                    )
                )
                continue
            for code, sent, got, name, unit, container in self._challan_items(c):
                line = self._compare(
                    f"{key}:{code}",
                    c.hub,
                    f"Trip {c.trip} to {hub}: {name}",
                    sent,
                    got,
                    unit,
                    "Sent and received do not match",
                    in_transit=True,
                )
                if line.status == ACCOUNTED and container:
                    self.explained_transit[container] += int(line.difference)
                lines.append(line)
        return lines or [
            Line("G5", self.m.plant, "Dispatch", MISSING, note="No challan recorded yet")
        ]

    def _challan_items(self, c: Challan):
        for code, sent in c.products.items():
            p = self.m.products[code]
            yield code, sent, c.received_products.get(code, 0), p.name, p.unit, p.container
        for code, sent in c.crates.items():
            name = self.m.containers[code].name
            yield code, sent, (c.received_crates or {}).get(code, 0), name, "crates", code

    # G7
    def hub_products(self) -> list[Line]:
        lines = []
        for hub, name in self.m.hubs.items():
            count = self.f.counts.get(hub)
            expected = self._expected_products(hub)
            for code in sorted({*expected, *(count.products if count else {})}):
                product = self.m.products[code]
                key, label = f"G7:{hub}:{code}", f"{name}: {product.name}"
                if count is None:
                    lines.append(Line(key, hub, label, MISSING, note="Hub not counted yet"))
                else:
                    lines.append(
                        self._compare(
                            key,
                            hub,
                            label,
                            expected.get(code, 0),
                            count.products.get(code, 0),
                            product.unit,
                            "Closing stock does not match",
                        )
                    )
        if self.g7_confirmed:
            return lines or [Line("G7", None, "Hub products", MISSING, note="Nothing recorded yet")]
        for line in lines:
            line.status, line.explainable = PENDING, False
            line.note = "Shown for information until the MilkMaster boundary is confirmed"
        return lines or [
            Line("G7", None, "Hub products", PENDING, note="MilkMaster boundary not confirmed")
        ]

    def _expected_products(self, hub: str) -> dict[str, int]:
        total: dict[str, int] = defaultdict(int)
        for (site, code), units in self.f.opening.hub_products.items():
            if site == hub:
                total[code] += units
        for c in self.f.challans:
            if c.hub == hub:
                for code, units in (c.received_products or {}).items():
                    total[code] += units
        for r in self.f.routes:
            if r.hub == hub:
                for code, units in r.issued.items():
                    total[code] += r.undelivered.get(code, 0) - units
        return total

    def _issued_containers(self, route: RouteDay) -> dict[str, int]:
        total: dict[str, int] = defaultdict(int)
        for code, units in route.issued.items():
            if container := self.m.products[code].container:
                total[container] += units
        return total

    def _received(self, hub: str, container: str) -> int:
        total = 0
        for c in self.f.challans:
            if c.hub == hub and c.received_products is not None:
                total += (c.received_crates or {}).get(container, 0)
                total += self._containers_in(c.received_products, container)
        return total

    def _containers_in(self, products: dict[str, int], container: str) -> int:
        return sum(
            units
            for code, units in products.items()
            if self.m.products[code].container == container
        )

    # G8 and G9
    def hub_containers(self, gate: str, kind: str) -> list[Line]:
        lines: list[Line] = []
        for hub, hub_name in self.m.hubs.items():
            if kind == "bottle":
                for route in self.f.routes:
                    if route.hub == hub:
                        lines += self._delivery_person(gate, route)
            count = self.f.counts.get(hub)
            if count is None:
                lines.append(
                    Line(
                        f"{gate}:{hub}",
                        hub,
                        f"{hub_name}: closing count",
                        MISSING,
                        note="Hub not counted yet",
                    )
                )
                continue
            for info in self.m.containers.values():
                if info.kind == kind:
                    lines += self._hub_balance(gate, hub, hub_name, info, count)
        return lines or [Line(gate, None, "Hubs", NONE, note=f"No {kind}s were in use today")]

    def _delivery_person(self, gate: str, route: RouteDay) -> list[Line]:
        person = self.m.people[route.person]
        who = f"{person}, {self.m.routes[route.route]}"
        if route.returns is None:
            return [
                Line(
                    f"{gate}:{route.route}:{route.person}",
                    route.hub,
                    who,
                    MISSING,
                    note="Return not recorded yet",
                )
            ]
        lines, issued = [], self._issued_containers(route)
        for code in sorted({*issued, *route.returns}):
            r = route.returns.get(code, RouteReturn(0))
            out = issued.get(code, 0) + r.recovered
            answered = r.returned + r.in_exchange + r.customer_damaged + r.proven_broken
            line = Line(
                f"{gate}:{route.route}:{route.person}:{code}",
                route.hub,
                f"{who}: {self.m.containers[code].name}",
                PASS,
                Decimal(out),
                Decimal(answered),
                Decimal(out - answered),
                "bottles",
            )
            basis = f"route {route.route}"
            if line.difference > 0:
                line.status, line.note = ACCOUNTED, f"Charged to {person}"
                self.charges.append(
                    ChargeLine(
                        route.hub,
                        route.person,
                        "delivery_person",
                        code,
                        "shortage",
                        basis,
                        int(line.difference),
                    )
                )
            elif line.difference < 0:
                line.status, line.note = OPEN, "More bottles claimed than were taken out"
                self._explain(line)
                if line.status == ACCOUNTED:
                    self.explained_overclaim[code] += int(line.difference)
            if r.proven_broken:
                self.charges.append(
                    ChargeLine(
                        route.hub,
                        route.person,
                        "delivery_person",
                        code,
                        "proven_breakage",
                        basis,
                        r.proven_broken,
                    )
                )
            lines.append(line)
        return lines

    def _hub_balance(self, gate, hub, hub_name, info, count) -> list[Line]:
        opening = self.f.opening.hub_containers.get((hub, info.code), 0)
        received = self._received(hub, info.code)
        issued = returned = 0
        for route in self.f.routes:
            if route.hub == hub:
                issued += self._issued_containers(route).get(info.code, 0)
                if route.returns and info.code in route.returns:
                    # Broken bottles are inside `returned`. Taking them off again
                    # would count the same loss twice.
                    returned += route.returns[info.code].returned
        sent_back = sum(e.sent.get(info.code, 0) for e in self.f.empties if e.hub == hub)
        expected = opening + received - issued + returned - sent_back
        counted = count.containers.get(info.code, 0)
        if not any((opening, received, issued, returned, sent_back, counted)):
            return []
        line = Line(
            f"{gate}:{hub}:{info.code}",
            hub,
            f"{hub_name}: {info.name}",
            PASS,
            Decimal(expected),
            Decimal(counted),
            Decimal(expected - counted),
            f"{info.kind}s",
        )
        self._charge_or_open(line, hub, "hub_incharge", info, "hub closing")
        if line.status == ACCOUNTED and line.difference < 0:
            self.explained_overclaim[info.code] += int(line.difference)
        return [line]

    def _charge_or_open(self, line: Line, site: str, role: str, info: ContainerInfo, basis: str):
        """A shortage goes to whoever holds the site. A surplus has to be explained."""
        if line.difference > 0:
            person = self.m.responsible.get(site)
            if person is None:
                line.status, line.note = OPEN, "Nobody is assigned to answer for this site"
                return
            line.status = ACCOUNTED
            line.note = f"Charged to {self.m.people[person]}"
            if info.kind == "crate":
                line.note = f"Recorded against {self.m.people[person]}, no deduction for crates"
            self.charges.append(
                ChargeLine(site, person, role, info.code, "shortage", basis, int(line.difference))
            )
        elif line.difference < 0:
            line.status, line.note = OPEN, "More counted than the records allow"
            self._explain(line)

    # G10
    def plant_wash(self) -> list[Line]:
        plant, lines = self.m.plant, []
        received: dict[str, int] = defaultdict(int)
        waiting = False
        for load in self.f.empties:
            label = f"Return load {load.trip} from {self.m.hubs[load.hub]}"
            key = f"G10:{load.trip}:{load.hub}"
            if load.received is None:
                waiting = True
                lines.append(
                    Line(
                        key, plant, label, MISSING, note="Waiting for the plant to confirm receipt"
                    )
                )
                continue
            for code, sent in load.sent.items():
                got = load.received.get(code, 0)
                received[code] += got
                info = self.m.containers[code]
                line = self._compare(
                    f"{key}:{code}",
                    plant,
                    f"{label}: {info.name}",
                    sent,
                    got,
                    f"{info.kind}s",
                    "Sent back and received do not match",
                    in_transit=True,
                )
                if line.status == ACCOUNTED:
                    self.explained_transit[code] += int(line.difference)
                lines.append(line)
        for code in sorted({*received, *self.f.washed}):
            info, got = self.m.containers[code], received.get(code, 0)
            if code not in self.f.washed:
                if got:
                    lines.append(
                        Line(
                            f"G10:wash:{code}",
                            plant,
                            f"Wash: {info.name}",
                            MISSING,
                            note="Wash not recorded yet",
                        )
                    )
                continue
            washed, broken = self.f.washed[code]
            line = Line(
                f"G10:wash:{code}",
                plant,
                f"Wash: {info.name}",
                PASS,
                Decimal(got),
                Decimal(washed + broken),
                Decimal(got - washed - broken),
                f"{info.kind}s",
                note=f"{washed} washed, {broken} broken",
            )
            if waiting and line.difference:
                line.status, line.note = MISSING, "A return load is still to be confirmed"
            else:
                self._charge_or_open(line, plant, "plant_supervisor", info, "plant wash")
            lines.append(line)
        return lines or [Line("G10", plant, "Wash", NONE, note="Nothing came back today")]

    # G11
    def full_circle(self) -> list[Line]:
        """Follow each container round the whole loop, using only the end points.

        This does not add up the earlier gates. It compares what left the plant
        with what came back and what can be physically located, then asks whether
        the charges and explanations cover exactly that loss.
        """
        uncounted = [name for hub, name in self.m.hubs.items() if hub not in self.f.counts]
        if uncounted:
            return [
                Line(
                    "G11",
                    None,
                    "Full circle",
                    MISSING,
                    note=f"Waiting for the count at {' and '.join(uncounted)}",
                )
            ]
        lines, closing = [], self.closing()
        for code, info in self.m.containers.items():
            opening = self.f.opening.customer_held.get(code, 0) + sum(
                n for (_, c), n in self.f.opening.hub_containers.items() if c == code
            )
            sent = sum(
                c.crates.get(code, 0) + self._containers_in(c.products, code)
                for c in self.f.challans
                if c.dispatched
            )
            back = sum((e.received or {}).get(code, 0) for e in self.f.empties)
            located = closing.customer_held.get(code, 0) + sum(
                n for (_, c), n in closing.hub_containers.items() if c == code
            )
            if not any((opening, sent, back, located)):
                continue
            still_out = opening + sent - back
            true_loss = still_out - located
            damaged = sum(
                r.returns[code].customer_damaged
                for r in self.f.routes
                if r.returns and code in r.returns
            )
            covered = (
                damaged
                + sum(
                    c.quantity
                    for c in self.charges
                    if c.container == code and c.site != self.m.plant
                )
                + self.explained_transit[code]
                + self.explained_overclaim[code]
            )
            residual = true_loss - covered
            line = Line(
                f"G11:{code}",
                None,
                info.name,
                PASS if residual == 0 else OPEN,
                Decimal(true_loss),
                Decimal(covered),
                Decimal(residual),
                f"{info.kind}s",
                note=f"{still_out} still out, {located} located, true loss {true_loss}",
            )
            if residual:
                line.note += ". Settle the open differences in the earlier gates"
            elif true_loss:
                line.status = ACCOUNTED
            lines.append(line)
        return lines or [Line("G11", None, "Full circle", MISSING, note="Nothing recorded yet")]

    def closing(self) -> Balances:
        result = Balances(customer_held=dict(self.f.opening.customer_held))
        for hub in self.m.hubs:
            count = self.f.counts.get(hub)
            if count:
                result.hub_containers |= {(hub, c): n for c, n in count.containers.items()}
                result.hub_products |= {(hub, p): n for p, n in count.products.items()}
            else:  # not counted: carry the last known position forward
                for source, target in (
                    (self.f.opening.hub_containers, result.hub_containers),
                    (self.f.opening.hub_products, result.hub_products),
                ):
                    target |= {k: n for k, n in source.items() if k[0] == hub}
        for route in self.f.routes:
            for code, r in (route.returns or {}).items():
                held = result.customer_held.get(code, 0)
                result.customer_held[code] = held + r.in_exchange - r.recovered
        return result


def reconcile(masters: Masters, facts: DayFacts, g7_confirmed: bool = False) -> DayResult:
    """Run every gate for one business day."""
    day = _Day(masters, facts, g7_confirmed)
    # G11 reads the charges and explanations the earlier gates collect, so it runs last.
    results = [
        day.milk_collected(),
        day.litres_packed(),
        day.production_yield(),
        day.challans(),
        day.hub_products(),
        day.hub_containers("G8", "bottle"),
        day.hub_containers("G9", "crate"),
        day.plant_wash(),
        day.full_circle(),
    ]
    gates = [
        Gate(code, title, max((x.status for x in lines), key=SEVERITY.index), lines)
        for (code, title), lines in zip(GATES, results, strict=True)
    ]
    return DayResult(gates, day.charges, day.closing())


def score_penalty(bottles: int) -> int:
    """Marks taken off the monthly score for bottles short."""
    if bottles <= 0:
        return 0
    if bottles <= 5:
        return -2
    if bottles <= 10:
        return -4
    return -6


def _n(value: Decimal) -> str:
    return f"{value.normalize():f}"
