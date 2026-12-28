"""One test for each case that failed in the baseline.

`pytest tests/test_regressions.py --target baseline` shows them failing.
"""

import pytest

from tests.conftest import run_together


@pytest.mark.parametrize(
    "query", ["page=0", "page=-1", "page_size=-5", "page_size=1000000", "status=lost"]
)
def test_invalid_filters_return_422(client, query):
    assert client.get(f"/orders?{query}").status_code == 422


def test_summary_works_for_a_customer_without_orders(client):
    response = client.get("/customers/2/summary")
    assert response.status_code == 200
    assert response.json() == {
        "id": 2,
        "name": "Ravi",
        "orders": 0,
        "total_spent": 0,
        "average_order": 0,
    }


def test_order_for_unknown_customer_returns_404(client, order):
    assert order(customer_id=999, mouse=1).status_code == 404


def test_order_for_unknown_product_returns_404_and_saves_nothing(client, db):
    body = {
        "customer_id": 1,
        "items": [{"product_id": 1, "quantity": 1}, {"product_id": 999, "quantity": 1}],
    }
    assert client.post("/orders", json=body).status_code == 404
    assert db.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
    assert db.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0] == 100


@pytest.mark.parametrize("quantity", [0, -5])
def test_quantity_must_be_positive(client, order, quantity):
    assert order(mouse=quantity).status_code == 422


def test_empty_order_is_rejected(client, order):
    assert order().status_code == 422


def test_the_last_item_cannot_be_sold_twice(client, db, order):
    # Open the pooled connections first, so that the orders really overlap.
    run_together(8, lambda: client.get("/customers/1/summary"))
    run_together(8, lambda: order(keyboard=1))
    codes = [response.status_code for response in run_together(8, lambda: order(last=1))]
    assert sorted(codes) == [201] + [409] * 7
    assert db.execute("SELECT stock FROM products WHERE id = 3").fetchone()[0] == 0


def test_listing_orders_uses_a_fixed_number_of_queries(client, order):
    for _ in range(5):
        order(keyboard=1, mouse=1)
    response = client.get("/orders")
    assert len(response.json()["orders"]) == 5
    assert '"1 queries"' in response.headers["Server-Timing"]
