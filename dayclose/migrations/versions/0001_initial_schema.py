"""Initial schema"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

APPEND_ONLY = ("operation_events", "site_signoffs", "charges", "day_locks")


def _make_append_only() -> None:
    """Refuse updates and deletes in the database itself, not only in the app."""
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
            END $$
            """
        )
        for table in APPEND_ONLY:
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE OR TRUNCATE "
                f"ON {table} FOR EACH STATEMENT EXECUTE FUNCTION refuse_change()"
            )
        return
    for table in APPEND_ONLY:
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{action.lower()} BEFORE {action} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
            )


def upgrade() -> None:
    op.create_table(
        "containers",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("deduction_paise", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_containers")),
    )
    op.create_table(
        "people",
        sa.Column("id", sa.String(length=24), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("pin_hash", sa.String(length=200), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("failed_logins", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_people")),
    )
    op.create_table(
        "sites",
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_sites")),
    )
    op.create_table(
        "vendors",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("pricing_mode", sa.String(length=10), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_vendors")),
    )
    op.create_table(
        "charges",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("site_code", sa.String(length=12), nullable=False),
        sa.Column("person_id", sa.String(length=24), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("container_code", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("basis", sa.String(length=80), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("rate_paise", sa.Integer(), nullable=False),
        sa.Column("amount_paise", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_charges_quantity")),
        sa.ForeignKeyConstraint(
            ["container_code"], ["containers.code"], name=op.f("fk_charges_container_code")
        ),
        sa.ForeignKeyConstraint(["person_id"], ["people.id"], name=op.f("fk_charges_person_id")),
        sa.ForeignKeyConstraint(["site_code"], ["sites.code"], name=op.f("fk_charges_site_code")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_charges")),
        sa.UniqueConstraint(
            "business_date",
            "site_code",
            "person_id",
            "role",
            "container_code",
            "kind",
            "basis",
            name="uq_charges_once",
        ),
    )
    with op.batch_alter_table("charges", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_charges_business_date"), ["business_date"], unique=False
        )

    op.create_table(
        "day_locks",
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("locked_by", sa.String(length=24), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "snapshot",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "balances",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("seal", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["locked_by"], ["people.id"], name=op.f("fk_day_locks_locked_by")),
        sa.PrimaryKeyConstraint("business_date", name=op.f("pk_day_locks")),
    )
    op.create_table(
        "login_sessions",
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("person_id", sa.String(length=24), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["person_id"], ["people.id"], name=op.f("fk_login_sessions_person_id")
        ),
        sa.PrimaryKeyConstraint("token_hash", name=op.f("pk_login_sessions")),
    )
    op.create_table(
        "operation_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("op", sa.String(length=30), nullable=False),
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("site_code", sa.String(length=12), nullable=True),
        sa.Column("actor_id", sa.String(length=24), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=True),
        sa.Column(
            "payload",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=False),
        sa.Column("natural_key", sa.String(length=160), nullable=True),
        sa.Column("natural_rev", sa.Integer(), nullable=True),
        sa.Column("reverses_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('applied', 'refused')", name=op.f("ck_operation_events_status")
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["people.id"], name=op.f("fk_operation_events_actor_id")
        ),
        sa.ForeignKeyConstraint(
            ["reverses_id"], ["operation_events.id"], name=op.f("fk_operation_events_reverses_id")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_operation_events")),
        sa.UniqueConstraint("idempotency_key", name=op.f("uq_operation_events_idempotency_key")),
        sa.UniqueConstraint("natural_key", "natural_rev", name="uq_operation_events_natural"),
        sa.UniqueConstraint("reverses_id", name=op.f("uq_operation_events_reverses_id")),
    )
    with op.batch_alter_table("operation_events", schema=None) as batch_op:
        batch_op.create_index("ix_operation_events_day", ["business_date", "status"], unique=False)

    op.create_table(
        "products",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("unit", sa.String(length=20), nullable=False),
        sa.Column("litres_per_unit", sa.Numeric(precision=8, scale=3), nullable=True),
        sa.Column("container_code", sa.String(length=20), nullable=True),
        sa.ForeignKeyConstraint(
            ["container_code"], ["containers.code"], name=op.f("fk_products_container_code")
        ),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_products")),
    )
    op.create_table(
        "role_assignments",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("person_id", sa.String(length=24), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("site_code", sa.String(length=12), nullable=True),
        sa.ForeignKeyConstraint(
            ["person_id"], ["people.id"], name=op.f("fk_role_assignments_person_id")
        ),
        sa.ForeignKeyConstraint(
            ["site_code"], ["sites.code"], name=op.f("fk_role_assignments_site_code")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_role_assignments")),
        sa.UniqueConstraint(
            "person_id", "role", "site_code", name=op.f("uq_role_assignments_person_id")
        ),
    )
    op.create_table(
        "routes",
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("hub_code", sa.String(length=12), nullable=False),
        sa.ForeignKeyConstraint(["hub_code"], ["sites.code"], name=op.f("fk_routes_hub_code")),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_routes")),
    )
    op.create_table(
        "site_signoffs",
        sa.Column("business_date", sa.Date(), nullable=False),
        sa.Column("site_code", sa.String(length=12), nullable=False),
        sa.Column("reconciliation_id", sa.String(length=40), nullable=False),
        sa.Column("signed_by", sa.String(length=24), nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["signed_by"], ["people.id"], name=op.f("fk_site_signoffs_signed_by")
        ),
        sa.ForeignKeyConstraint(
            ["site_code"], ["sites.code"], name=op.f("fk_site_signoffs_site_code")
        ),
        sa.PrimaryKeyConstraint("business_date", "site_code", name=op.f("pk_site_signoffs")),
        sa.UniqueConstraint("reconciliation_id", name=op.f("uq_site_signoffs_reconciliation_id")),
    )
    op.create_table(
        "vendor_rates",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("vendor_code", sa.String(length=20), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("rate_paise", sa.Integer(), nullable=False),
        sa.Column("snf_rate_paise", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["vendor_code"], ["vendors.code"], name=op.f("fk_vendor_rates_vendor_code")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_vendor_rates")),
        sa.UniqueConstraint(
            "vendor_code", "effective_from", name=op.f("uq_vendor_rates_vendor_code")
        ),
    )
    op.create_table(
        "recipe_standards",
        sa.Column("product_code", sa.String(length=20), nullable=False),
        sa.Column("min_yield", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.Column("max_yield", sa.Numeric(precision=8, scale=4), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_code"], ["products.code"], name=op.f("fk_recipe_standards_product_code")
        ),
        sa.PrimaryKeyConstraint("product_code", name=op.f("pk_recipe_standards")),
    )
    _make_append_only()


def downgrade() -> None:
    op.drop_table("recipe_standards")
    op.drop_table("vendor_rates")
    op.drop_table("site_signoffs")
    op.drop_table("routes")
    op.drop_table("role_assignments")
    op.drop_table("products")
    with op.batch_alter_table("operation_events", schema=None) as batch_op:
        batch_op.drop_index("ix_operation_events_day")

    op.drop_table("operation_events")
    op.drop_table("login_sessions")
    op.drop_table("day_locks")
    with op.batch_alter_table("charges", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_charges_business_date"))

    op.drop_table("charges")
    op.drop_table("vendors")
    op.drop_table("sites")
    op.drop_table("people")
    op.drop_table("containers")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP FUNCTION refuse_change()")
