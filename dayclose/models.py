"""Database tables.

Masters can be edited. Everything that records what happened (events, sign-offs,
charges, locks) is append-only, and the database itself refuses updates and deletes.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

Json = JSON().with_variant(JSONB(), "postgresql")


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class Site(Base):
    __tablename__ = "sites"
    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(10))  # plant | hub


class Person(Base):
    __tablename__ = "people"
    id: Mapped[str] = mapped_column(String(24), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    pin_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)
    failed_logins: Mapped[int] = mapped_column(default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RoleAssignment(Base):
    """One person may hold several roles, so roles are rows, not a column."""

    __tablename__ = "role_assignments"
    __table_args__ = (UniqueConstraint("person_id", "role", "site_code"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id"))
    role: Mapped[str] = mapped_column(String(30))
    site_code: Mapped[str | None] = mapped_column(ForeignKey("sites.code"))


class LoginSession(Base):
    __tablename__ = "login_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Container(Base):
    __tablename__ = "containers"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(10))  # bottle | crate
    deduction_paise: Mapped[int] = mapped_column(default=0)


class Product(Base):
    __tablename__ = "products"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(20))
    litres_per_unit: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    container_code: Mapped[str | None] = mapped_column(ForeignKey("containers.code"))


class Vendor(Base):
    __tablename__ = "vendors"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    pricing_mode: Mapped[str] = mapped_column(String(10))  # fixed | fat_snf
    active: Mapped[bool] = mapped_column(default=True)


class VendorRate(Base):
    __tablename__ = "vendor_rates"
    __table_args__ = (UniqueConstraint("vendor_code", "effective_from"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_code: Mapped[str] = mapped_column(ForeignKey("vendors.code"))
    effective_from: Mapped[date] = mapped_column(Date)
    rate_paise: Mapped[int]  # per litre when fixed, per kg of fat when fat_snf
    snf_rate_paise: Mapped[int | None]


class RecipeStandard(Base):
    """Accepted output per litre of milk."""

    __tablename__ = "recipe_standards"
    product_code: Mapped[str] = mapped_column(ForeignKey("products.code"), primary_key=True)
    min_yield: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    max_yield: Mapped[Decimal] = mapped_column(Numeric(8, 4))


class Route(Base):
    __tablename__ = "routes"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    hub_code: Mapped[str] = mapped_column(ForeignKey("sites.code"))


class OperationEvent(Base):
    """The journal. One row for every attempt, applied or refused."""

    __tablename__ = "operation_events"
    __table_args__ = (
        # Only applied events carry a natural key, so this is the duplicate guard.
        # The revision goes up when an entry is reversed, which lets it be re-entered.
        UniqueConstraint("natural_key", "natural_rev", name="uq_operation_events_natural"),
        CheckConstraint("status IN ('applied', 'refused')", name="status"),
        Index("ix_operation_events_day", "business_date", "status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), unique=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    op: Mapped[str] = mapped_column(String(30))
    business_date: Mapped[date] = mapped_column(Date)
    site_code: Mapped[str | None] = mapped_column(String(12))
    actor_id: Mapped[str] = mapped_column(ForeignKey("people.id"))
    role: Mapped[str | None] = mapped_column(String(30))
    payload: Mapped[dict] = mapped_column(Json)
    status: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str | None] = mapped_column(String(500))
    http_status: Mapped[int] = mapped_column(default=201)
    natural_key: Mapped[str | None] = mapped_column(String(160))
    natural_rev: Mapped[int | None]
    reverses_id: Mapped[int | None] = mapped_column(ForeignKey("operation_events.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SiteSignoff(Base):
    __tablename__ = "site_signoffs"
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    site_code: Mapped[str] = mapped_column(ForeignKey("sites.code"), primary_key=True)
    reconciliation_id: Mapped[str] = mapped_column(String(40), unique=True)
    signed_by: Mapped[str] = mapped_column(ForeignKey("people.id"))
    signed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Charge(Base):
    """Posted when a site signs. A proven breakage is posted with no money."""

    __tablename__ = "charges"
    __table_args__ = (
        UniqueConstraint(
            "business_date",
            "site_code",
            "person_id",
            "role",
            "container_code",
            "kind",
            "basis",
            name="uq_charges_once",
        ),
        CheckConstraint("quantity > 0", name="quantity"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    business_date: Mapped[date] = mapped_column(Date, index=True)
    site_code: Mapped[str] = mapped_column(ForeignKey("sites.code"))
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id"))
    role: Mapped[str] = mapped_column(String(30))
    container_code: Mapped[str] = mapped_column(ForeignKey("containers.code"))
    kind: Mapped[str] = mapped_column(String(20))  # shortage | proven_breakage
    basis: Mapped[str] = mapped_column(String(80))
    quantity: Mapped[int]
    rate_paise: Mapped[int]
    amount_paise: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class DayLock(Base):
    __tablename__ = "day_locks"
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)
    locked_by: Mapped[str] = mapped_column(ForeignKey("people.id"))
    locked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    snapshot: Mapped[dict] = mapped_column(Json)
    balances: Mapped[dict] = mapped_column(Json)
    seal: Mapped[str] = mapped_column(String(64))
