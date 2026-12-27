"""What staff can record: the shape of each entry, who may make it, and what makes
two entries the same entry."""

from datetime import time
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Code = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")]
Units = Annotated[int, Field(gt=0, le=100_000)]
Count = Annotated[int, Field(ge=0, le=100_000)]
Litres = Annotated[Decimal, Field(gt=0, le=100_000, decimal_places=3)]
LitresOrZero = Annotated[Decimal, Field(ge=0, le=100_000, decimal_places=3)]
Reason = Annotated[str, Field(min_length=5, max_length=300)]
UnitMap = Annotated[dict[Code, Units], Field(max_length=40)]
CountMap = Annotated[dict[Code, Count], Field(max_length=40)]

FOUNDER = "founder"
HEAD = "head_of_distribution"
HUB = "hub_incharge"
SUPERVISOR = "plant_supervisor"
PACKER = "packaging_operator"
DRIVER = "van_driver"
COORDINATOR = "dispatch_coordinator"
DELIVERY = "delivery_person"

ROLE_NAMES = {
    FOUNDER: "Founder",
    HEAD: "Head of Distribution",
    HUB: "Hub incharge",
    SUPERVISOR: "Plant supervisor",
    PACKER: "Packaging operator",
    DRIVER: "Van driver",
    COORDINATOR: "Dispatch and crate coordinator",
    DELIVERY: "Delivery person",
}


class Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    def key(self) -> str:
        raise NotImplementedError

    def hub_code(self) -> str | None:
        """The hub this entry belongs to, or None for a plant or network entry."""
        return getattr(self, "hub", None)

    def codes(self) -> dict[str, set[str]]:
        """Master records this entry refers to, checked before it is written."""
        return {}


class OpeningBalance(Entry):
    container: Code
    hub: Code | None = None  # None means held by customers
    quantity: Count

    def key(self):
        return f"{self.container}:{self.hub or 'customers'}"

    def hub_code(self):
        return None

    def codes(self):
        return {"containers": {self.container}, "hubs": {self.hub} if self.hub else set()}


class MilkCollection(Entry):
    vendor: Code
    shift: Literal["morning", "evening"]
    purity: Literal["accepted", "rejected", "no_supply"] = "accepted"
    litres: LitresOrZero = Decimal(0)
    slip_litres: LitresOrZero = Decimal(0)
    fat: Annotated[Decimal, Field(gt=0, le=15, decimal_places=2)] | None = None
    snf: Annotated[Decimal, Field(gt=0, le=15, decimal_places=2)] | None = None
    collected_at: time | None = None

    @model_validator(mode="after")
    def _consistent(self):
        if self.purity == "no_supply":
            if self.litres or self.slip_litres:
                raise ValueError("a no-supply entry cannot carry litres")
        elif not self.litres or not self.slip_litres or self.collected_at is None:
            raise ValueError("litres, slip litres and collection time are required")
        return self

    def key(self):
        return f"{self.vendor}:{self.shift}"

    def codes(self):
        return {"vendors": {self.vendor}}


class MilkDraw(Entry):
    lot: Code
    litres: Litres

    def key(self):
        return self.lot


class Packaging(Entry):
    lot: Code
    product: Code
    units: Units

    def key(self):
        return f"{self.lot}:{self.product}"

    def codes(self):
        return {"products": {self.product}}


class MilkLoss(Entry):
    lot: Code
    litres: Litres
    reason: Reason

    def key(self):
        return f"{self.lot}:{self.reason.casefold()[:80]}"


class ProductionEntry(Entry):
    lot: Code
    product: Code
    milk_litres: Litres
    output: Litres

    def key(self):
        return f"{self.lot}:{self.product}"

    def codes(self):
        return {"products": {self.product}}


class HubLoad(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hub: Code
    products: UnitMap = {}
    crates: UnitMap = {}


class Dispatch(Entry):
    """One pickup, split across the hubs. The split must add up to what was loaded."""

    trip: Code
    loaded: UnitMap
    loads: Annotated[list[HubLoad], Field(min_length=1, max_length=10)]

    @model_validator(mode="after")
    def _split_adds_up(self):
        hubs = [x.hub for x in self.loads]
        if len(hubs) != len(set(hubs)):
            raise ValueError("each hub can appear only once on a trip")
        if any(not x.products and not x.crates for x in self.loads):
            raise ValueError("a hub load cannot be empty")
        split: dict[str, int] = {}
        for load in self.loads:
            for product, units in load.products.items():
                split[product] = split.get(product, 0) + units
        if split != self.loaded:
            product = next(
                p for p in sorted({*split, *self.loaded}) if split.get(p) != self.loaded.get(p)
            )
            raise ValueError(
                f"the hub split for {product} is {split.get(product, 0)}, "
                f"but {self.loaded.get(product, 0)} were loaded"
            )
        return self

    def key(self):
        return self.trip

    def codes(self):
        return {
            "products": set(self.loaded),
            "hubs": {x.hub for x in self.loads},
            "crates": {c for x in self.loads for c in x.crates},
        }


class DispatchConfirm(Entry):
    trip: Code

    def key(self):
        return self.trip


class HubReceipt(Entry):
    trip: Code
    hub: Code
    products: CountMap = {}
    crates: CountMap = {}

    def key(self):
        return f"{self.trip}:{self.hub}"

    def codes(self):
        return {"hubs": {self.hub}, "products": set(self.products), "crates": set(self.crates)}


class RouteIssue(Entry):
    hub: Code
    route: Code
    person: Code
    products: Annotated[dict[Code, Units], Field(min_length=1, max_length=40)]

    def key(self):
        return f"{self.route}:{self.person}"

    def codes(self):
        return {"hubs": {self.hub}, "products": set(self.products), "routes": {self.route}}


class ReturnLine(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    returned: Count
    broken: Count = 0
    in_exchange: Count = 0
    recovered: Count = 0
    customer_damaged: Count = 0
    proven_broken: Count = 0
    evidence: Annotated[str, Field(max_length=200)] = ""

    @model_validator(mode="after")
    def _consistent(self):
        if self.broken > self.returned:
            raise ValueError("broken bottles are part of the returned count and cannot exceed it")
        if self.proven_broken and len(self.evidence) < 3:
            raise ValueError("breakage on the route needs a GPS evidence reference")
        return self


class RouteReturnEntry(Entry):
    hub: Code
    route: Code
    person: Code
    containers: Annotated[dict[Code, ReturnLine], Field(min_length=1, max_length=20)]
    undelivered: CountMap = {}

    def key(self):
        return f"{self.route}:{self.person}"

    def codes(self):
        return {
            "hubs": {self.hub},
            "routes": {self.route},
            "bottles": set(self.containers),
            "products": set(self.undelivered),
        }


class EmptiesDispatch(Entry):
    trip: Code
    hub: Code
    containers: Annotated[dict[Code, Units], Field(min_length=1, max_length=20)]

    def key(self):
        return f"{self.trip}:{self.hub}"

    def codes(self):
        return {"hubs": {self.hub}, "containers": set(self.containers)}


class EmptiesReceipt(Entry):
    trip: Code
    from_hub: Code
    containers: CountMap

    def key(self):
        return f"{self.trip}:{self.from_hub}"

    def codes(self):
        return {"hubs": {self.from_hub}, "containers": set(self.containers)}


class Wash(Entry):
    container: Code
    washed: Count
    broken: Count = 0

    def key(self):
        return self.container

    def codes(self):
        return {"containers": {self.container}}


class HubCountEntry(Entry):
    hub: Code
    containers: CountMap
    products: CountMap = {}

    def key(self):
        return self.hub

    def codes(self):
        return {
            "hubs": {self.hub},
            "containers": set(self.containers),
            "products": set(self.products),
        }


class Explain(Entry):
    """Accepts a difference that no charging rule covers, with a named reason."""

    line: Annotated[str, Field(min_length=3, max_length=120)]
    quantity: Annotated[Decimal, Field(decimal_places=3)]
    reason: Reason

    def key(self):
        return self.line


class Reverse(Entry):
    """Cancels an earlier entry. The original row stays in the journal."""

    event_id: Annotated[int, Field(gt=0)]
    reason: Reason

    def key(self):
        return str(self.event_id)


# op name -> (schema, roles that may record it, plain-language label)
OPERATIONS: dict[str, tuple[type[Entry], set[str], str]] = {
    "opening_balance": (OpeningBalance, {FOUNDER}, "Opening balance"),
    "milk_collection": (MilkCollection, {SUPERVISOR}, "Milk collection"),
    "milk_draw": (MilkDraw, {SUPERVISOR}, "Milk drawn for packing"),
    "packaging": (Packaging, {PACKER}, "Packaging"),
    "milk_loss": (MilkLoss, {PACKER, SUPERVISOR}, "Milk loss"),
    "production": (ProductionEntry, {PACKER, SUPERVISOR}, "Production"),
    "dispatch": (Dispatch, {PACKER}, "Dispatch"),
    "dispatch_confirm": (DispatchConfirm, {DRIVER, COORDINATOR}, "Load confirmed"),
    "hub_receipt": (HubReceipt, {HUB}, "Hub receipt"),
    "route_issue": (RouteIssue, {HUB}, "Issued to route"),
    "route_return": (RouteReturnEntry, {HUB}, "Route return"),
    "empties_dispatch": (EmptiesDispatch, {HUB}, "Empties sent back"),
    "empties_receipt": (EmptiesReceipt, {SUPERVISOR}, "Empties received"),
    "wash": (Wash, {SUPERVISOR}, "Plant wash"),
    "hub_count": (HubCountEntry, {HUB}, "Hub closing count"),
    "explain": (Explain, {HEAD, FOUNDER}, "Explanation"),
    "reverse": (Reverse, set(ROLE_NAMES), "Reversal"),
}
