from tests.conftest import run_together

DEAD_REDIS = "redis://127.0.0.1:1/0"


def queries(response) -> int:
    return int(response.headers["Server-Timing"].split('desc="')[1].split(" ")[0])


def test_second_request_is_answered_without_the_database(client, order):
    order(mouse=1)
    for path in ("/customers/1/summary", "/reports/top-products"):
        first, second = client.get(path), client.get(path)
        assert (queries(first), queries(second)) == (1, 0)
        assert first.json() == second.json()


def test_a_new_order_refreshes_the_customers_summary(client, order):
    order(mouse=1)
    assert client.get("/customers/1/summary").json()["orders"] == 1
    order(mouse=1)
    assert client.get("/customers/1/summary").json()["orders"] == 2


def test_requests_at_the_same_time_load_the_value_once(client, order):
    order(mouse=1)
    responses = run_together(8, lambda: client.get("/reports/top-products"))
    assert sum(queries(response) for response in responses) == 1


def test_the_app_works_without_redis(make_client):
    client = make_client(redis_url=DEAD_REDIS)
    body = {"customer_id": 1, "items": [{"product_id": 1, "quantity": 1}]}
    assert client.post("/orders", json=body).status_code == 201
    assert client.get("/customers/1/summary").json()["orders"] == 1
    assert client.get("/health").json() == {"status": "degraded", "cache": "down"}


def test_the_cache_can_be_turned_off(make_client):
    client = make_client(cache_enabled=False)
    assert [queries(client.get("/reports/top-products")) for _ in range(2)] == [1, 1]
