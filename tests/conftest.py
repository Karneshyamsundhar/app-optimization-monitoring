import importlib
import os
import threading

import psycopg
import pytest
from fastapi.testclient import TestClient
from redis import Redis

from app.config import Settings
from db.setup import create_indexes, create_schema

DATABASE_URL = os.getenv("TEST_DATABASE_URL", "postgresql://store:store@localhost:5432/store_test")
REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")


def pytest_addoption(parser):
    parser.addoption(
        "--target", choices=["app", "baseline"], default="app", help="which version to test"
    )


@pytest.fixture(scope="session")
def database():
    with psycopg.connect(DATABASE_URL, autocommit=True) as db:
        # These tests drop every table, so never run them on another database.
        if not db.info.dbname.endswith("_test"):
            pytest.exit("TEST_DATABASE_URL must name a database that ends in _test")
        create_schema(db)
        create_indexes(db)
        yield db


@pytest.fixture
def db(database):
    database.execute("TRUNCATE order_items, orders, products, customers RESTART IDENTITY")
    database.execute(
        """
        INSERT INTO customers (name, email) VALUES
            ('Asha', 'asha@example.com'), ('Ravi', 'ravi@example.com');
        INSERT INTO products (name, price, stock) VALUES
            ('Keyboard', 50.00, 100), ('Mouse', 19.99, 100), ('Last one', 10.00, 1);
        """
    )
    redis = Redis.from_url(REDIS_URL)
    redis.flushdb()
    redis.close()
    return database


@pytest.fixture
def make_client(db, request):
    clients = []

    def make(**overrides) -> TestClient:
        settings = Settings(
            _env_file=None, **{"database_url": DATABASE_URL, "redis_url": REDIS_URL, **overrides}
        )
        module = importlib.import_module(f"{request.config.getoption('--target')}.main")
        client = TestClient(module.create_app(settings), raise_server_exceptions=False)
        client.__enter__()
        clients.append(client)
        return client

    yield make
    for client in clients:
        client.__exit__(None, None, None)


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def order(client):
    def place(customer_id=1, **quantities):
        products = {"keyboard": 1, "mouse": 2, "last": 3}
        items = [{"product_id": products[n], "quantity": q} for n, q in quantities.items()]
        return client.post("/orders", json={"customer_id": customer_id, "items": items})

    return place


def run_together(count, action):
    """Call `action` from several threads at the same moment and return the results."""
    barrier = threading.Barrier(count)
    results = []

    def work():
        barrier.wait()
        results.append(action())

    threads = [threading.Thread(target=work) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results
