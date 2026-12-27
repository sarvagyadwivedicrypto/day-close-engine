"""Sign-in, and what each role can see over HTTP."""

import uuid

import pytest
from conftest import DAY

from dayclose.seed import record_finished_day


def post(client, headers, op, **payload):
    return client.post(
        "/api/operations",
        headers=headers,
        json={
            "idempotency_key": str(uuid.uuid4()),
            "op": op,
            "business_date": DAY.isoformat(),
            "payload": payload,
        },
    )


@pytest.mark.parametrize(
    "path",
    [
        "/api/me",
        "/api/masters",
        f"/api/days/{DAY}",
        f"/api/days/{DAY}/work",
        f"/api/days/{DAY}/journal",
        "/api/months/2026-12",
    ],
)
def test_everything_needs_a_sign_in(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer nope"}).status_code == 401


def test_wrong_pins_lock_the_account(client):
    for _ in range(5):
        assert (
            client.post("/api/login", json={"person_id": "east", "pin": "0000"}).status_code == 401
        )
    assert client.post("/api/login", json={"person_id": "east", "pin": "2468"}).status_code == 401
    assert client.post("/api/login", json={"person_id": "west", "pin": "2468"}).status_code == 200


def test_sign_out_ends_the_session(client, as_user):
    headers = as_user("east")
    assert client.get("/api/me", headers=headers).status_code == 200
    assert client.post("/api/logout", headers=headers).status_code == 204
    assert client.get("/api/me", headers=headers).status_code == 401


def test_status_codes(client, as_user):
    plant = as_user("plant")
    assert post(client, plant, "milk_draw", lot="L", litres="5").status_code == 201
    assert post(client, plant, "milk_draw", lot="L", litres="5").status_code == 409
    assert post(client, plant, "milk_draw", lot="L", litres="-5").status_code == 422
    assert post(client, as_user("east"), "milk_draw", lot="M", litres="5").status_code == 403
    assert post(client, plant, "nonsense").status_code == 422


def test_each_role_sees_only_its_own_part(client, as_user, db):
    record_finished_day(db, DAY)
    board = f"/api/days/{DAY}"
    whole = client.get(board, headers=as_user("founder")).json()
    assert len(whole["gates"]) == 9 and len(whole["sites"]) == 3

    east = client.get(board, headers=as_user("east")).json()
    assert {x["site"] for g in east["gates"] for x in g["lines"]} == {"EAST"}
    assert {c["site"] for c in east["charges"]} == {"EAST"}

    for person in ("dp1", "driver", "packer"):
        assert client.get(board, headers=as_user(person)).status_code == 403

    mine = client.get("/api/months/2026-12", headers=as_user("dp1")).json()
    assert [r["person"] for r in mine] == ["Karan Das"] and mine[0]["bottles_short"] == 2
    assert client.get("/api/months/2026-12", headers=as_user("dp2")).json() == []
    assert len(client.get("/api/months/2026-12", headers=as_user("founder")).json()) == 3

    work = client.get(f"{board}/work", headers=as_user("west")).json()
    assert {r["hub"] for r in work["routes"]} == {"WEST"}
    assert client.get(f"{board}/work", headers=as_user("dp1")).json()["routes"] == []


def test_people_are_listed_only_in_demo_mode(client):
    assert client.get("/api/config").json()["people"] == []


def test_security_headers(client):
    headers = client.get("/healthz").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-content-type-options"] == "nosniff"
