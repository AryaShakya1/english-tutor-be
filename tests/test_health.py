from sqlalchemy import text


def test_health_endpoint(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}
    assert res.headers["cache-control"] == "no-store"


def test_health_needs_no_session(client):  # TC-A36
    for headers in ({}, {"Cookie": "access_token=garbage"}):
        res = client.get("/api/health", headers=headers)
        assert res.status_code == 200 and res.json() == {"status": "ok"}


def test_test_database_is_reachable(engine):
    with engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


def test_clock_is_frozen(client, clock):
    assert client.app.state.now() == clock.now()
