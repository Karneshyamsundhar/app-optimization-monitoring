def test_created_order_is_listed_with_its_details(client, order):
    created = order(keyboard=2, mouse=1)
    assert created.status_code == 201
    listed = client.get("/orders").json()
    assert listed["orders"] == [created.json()]
    assert created.json()["total"] == 119.99
    assert created.json()["customer"]["email"] == "asha@example.com"
    assert [item["product"] for item in created.json()["items"]] == ["Keyboard", "Mouse"]


def test_orders_are_filtered_and_paged_newest_first(client, order, db):
    ids = [order(customer_id=c, mouse=1).json()["id"] for c in (1, 2, 1, 1)]
    db.execute("UPDATE orders SET status = 'shipped' WHERE id = %s", [ids[0]])

    first = client.get("/orders?email=ASHA@example.com&page_size=2").json()
    assert [o["id"] for o in first["orders"]] == [ids[3], ids[2]]
    assert first["has_more"] is True
    second = client.get("/orders?email=asha@example.com&page_size=2&page=2").json()
    assert [o["id"] for o in second["orders"]] == [ids[0]]
    assert second["has_more"] is False

    shipped = client.get("/orders?status=shipped").json()
    assert [o["id"] for o in shipped["orders"]] == [ids[0]]
    assert client.get("/orders?email=nobody@example.com").json()["orders"] == []


def test_summary_ignores_cancelled_orders(client, order, db):
    order(keyboard=1)
    cancelled = order(keyboard=10).json()["id"]
    order(keyboard=3)
    db.execute("UPDATE orders SET status = 'cancelled' WHERE id = %s", [cancelled])
    # The status was changed behind the app's back, so clear the cache with a new order.
    order(keyboard=2)
    summary = client.get("/customers/1/summary").json()
    assert (summary["orders"], summary["total_spent"], summary["average_order"]) == (3, 300, 100)
    assert client.get("/customers/999/summary").status_code == 404


def test_top_products_are_ranked_by_recent_revenue(client, order, db):
    order(keyboard=1, mouse=1)
    order(mouse=5)
    old = order(keyboard=50).json()["id"]
    db.execute("UPDATE orders SET created_at = now() - interval '40 days' WHERE id = %s", [old])
    report = client.get("/reports/top-products?days=30").json()
    assert [(p["name"], p["units"]) for p in report] == [("Mouse", 6), ("Keyboard", 1)]
    assert report[0]["revenue"] == 119.94


def test_repeated_product_becomes_one_line(client, db):
    line = {"product_id": 1, "quantity": 2}
    created = client.post("/orders", json={"customer_id": 1, "items": [line, line]}).json()
    assert [item["quantity"] for item in created["items"]] == [4]
    assert db.execute("SELECT stock FROM products WHERE id = 1").fetchone()[0] == 96
