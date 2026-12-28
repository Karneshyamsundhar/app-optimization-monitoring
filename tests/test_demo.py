import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from demo.main import create_app
from tests.conftest import DATABASE_URL, REDIS_URL


@pytest.fixture
def demo(db, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("REDIS_URL", REDIS_URL)
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        yield client
    get_settings.cache_clear()


def test_both_versions_answer(demo):
    assert "before and after" in demo.get("/").text
    assert demo.get("/orders").json() == demo.get("/before/orders").json()
    assert demo.get("/health").json()["status"] == "ok"


def test_the_demo_is_protected(demo):
    assert demo.post("/orders", json={}).status_code == 405
    assert demo.post("/before/orders", json={}).status_code == 405
    assert demo.get("/before/orders?page_size=100000").status_code == 400
