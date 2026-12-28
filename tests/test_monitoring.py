import json
import logging

from app.observability import JsonFormatter


def test_health(client):
    assert client.get("/health").json() == {"status": "ok", "cache": "up"}


def test_database_outage_returns_503(make_client):
    client = make_client(database_url="postgresql://x:x@127.0.0.1:1/x_test?connect_timeout=1")
    assert client.get("/health").status_code == 503


def test_metrics_group_requests_by_route(client):
    client.get("/customers/1/summary")
    client.get("/customers/2/summary")
    text = client.get("/metrics").text
    assert 'route="/customers/{customer_id}/summary",status="200"' in text
    assert "/customers/1/summary" not in text
    assert 'cache_requests_total{result="miss"}' in text


def test_each_request_is_logged_once_with_its_id(client, caplog):
    logging.getLogger().addHandler(caplog.handler)
    with caplog.at_level(logging.INFO):
        response = client.get("/orders", headers={"X-Request-ID": "abc-123"})
    logging.getLogger().removeHandler(caplog.handler)
    assert response.headers["X-Request-ID"] == "abc-123"
    entries = {
        id(r): json.loads(JsonFormatter().format(r))
        for r in caplog.records
        if r.name == "app.access"
    }
    (entry,) = entries.values()
    assert entry["request_id"] == "abc-123"
    assert (entry["route"], entry["status"], entry["db_queries"]) == ("/orders", 200, 1)


def test_unsafe_request_ids_are_replaced(client):
    response = client.get("/health", headers={"X-Request-ID": "bad id {}"})
    assert response.headers["X-Request-ID"] != "bad id {}"


def test_slow_queries_are_logged_without_parameters(make_client, caplog):
    client = make_client(slow_query_ms=0)
    logging.getLogger().addHandler(caplog.handler)
    client.get("/orders?email=private@example.com")
    logging.getLogger().removeHandler(caplog.handler)
    slow = [r for r in caplog.records if r.message == "slow query"]
    assert slow and "private@example.com" not in str(slow[0].fields)
