from alembic import context

from dayclose.models import Base

engine = context.config.attributes.get("engine")
if engine is None:
    from dayclose.db import engine

with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        compare_type=True,
        render_as_batch=connection.dialect.name == "sqlite",
    )
    with context.begin_transaction():
        context.run_migrations()
