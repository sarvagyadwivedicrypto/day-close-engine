"""Each test gets its own database. Set TEST_DATABASE_URL to run on PostgreSQL."""

import os
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from dayclose import service
from dayclose.api import app
from dayclose.db import get_db, make_engine, migrate
from dayclose.models import Person
from dayclose.seed import DEMO_PIN, seed_masters

DAY = date(2026, 12, 1)
POSTGRES = os.getenv("TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def template():
    """PostgreSQL only: migrate one database, then clone it for each test."""
    if not POSTGRES:
        yield None
        return
    name = f"template_{uuid.uuid4().hex[:12]}"
    admin = create_engine(POSTGRES, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f"CREATE DATABASE {name}"))
    engine = make_engine(admin.url.set(database=name).render_as_string(hide_password=False))
    migrate(engine)
    engine.dispose()
    yield admin, name
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture
def factory(tmp_path, template):
    if template is None:
        engine = make_engine(f"sqlite:///{tmp_path / 'test.db'}")
        migrate(engine)
        yield sessionmaker(engine, expire_on_commit=False)
        engine.dispose()
        return
    admin, source = template
    name = f"test_{uuid.uuid4().hex[:12]}"
    with admin.connect() as c:
        c.execute(text(f"CREATE DATABASE {name} TEMPLATE {source}"))
    engine = make_engine(admin.url.set(database=name).render_as_string(hide_password=False))
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()
    with admin.connect() as c:
        c.execute(text(f"DROP DATABASE {name} WITH (FORCE)"))


@pytest.fixture
def db(factory):
    with factory() as session:
        seed_masters(session)
        yield session


@pytest.fixture
def send(db):
    """send(person, op, **payload) -> the journal row."""

    def _send(who, op, day=DAY, key=None, **payload):
        actor = db.get(Person, who)
        return service.submit(db, actor, key or str(uuid.uuid4()), op, day, payload).event

    return _send


@pytest.fixture
def client(factory, db):
    db.commit()

    def _db():
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def as_user(client):
    def _as(person_id):
        token = client.post("/api/login", json={"person_id": person_id, "pin": DEMO_PIN})
        assert token.status_code == 200, token.text
        return {"Authorization": f"Bearer {token.json()['token']}"}

    return _as
