"""The "before" version, slow and buggy on purpose. Do not copy this code.

It has the same API as app/main.py and is used only to measure the improvement and to
prove that the regression tests catch the original bugs. The problems are numbered.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException

from app.config import Settings, get_settings
from app.database import Database
from app.observability import ObservabilityMiddleware, configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    database = Database(settings.database_url, settings.db_pool_size, settings.slow_query_ms)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        database.open()
        yield
        database.close()

    app = FastAPI(title="Store API (baseline)", lifespan=lifespan)
    app.add_middleware(ObservabilityMiddleware)

    @app.get("/orders")
    def list_orders(
        email: str | None = None, status: str | None = None, page: int = 1, page_size: int = 20
    ) -> dict[str, Any]:
        with database.session() as db:
            # 1. No validation: page=0 becomes a negative OFFSET and crashes.
            # 2. Loads one row per order here, then runs more queries for each (N+1).
            orders = db.all(
                """
                SELECT o.* FROM orders o JOIN customers c ON c.id = o.customer_id
                WHERE (%(email)s::text IS NULL OR lower(c.email) = lower(%(email)s))
                  AND (%(status)s::text IS NULL OR o.status = %(status)s)
                ORDER BY o.created_at DESC, o.id DESC LIMIT %(limit)s OFFSET %(offset)s
                """,
                {
                    "email": email,
                    "status": status,
                    "limit": page_size + 1,
                    "offset": (page - 1) * page_size,
                },
            )
            result = []
            for order in orders[:page_size]:
                customer = db.one("SELECT * FROM customers WHERE id = %s", [order["customer_id"]])
                items = db.all(
                    "SELECT * FROM order_items WHERE order_id = %s ORDER BY id", [order["id"]]
                )
                total = 0.0
                lines = []
                for item in items:
                    product = db.one("SELECT * FROM products WHERE id = %s", [item["product_id"]])
                    lines.append(
                        {
                            "product": product["name"],
                            "quantity": item["quantity"],
                            "unit_price": float(item["unit_price"]),
                        }
                    )
                    total += item["quantity"] * float(item["unit_price"])
                result.append(
                    {
                        "id": order["id"],
                        "status": order["status"],
                        "created_at": order["created_at"],
                        "customer": customer,
                        "items": lines,
                        "total": total,
                    }
                )
        return {"orders": result, "page": page, "has_more": len(orders) > page_size}

    @app.get("/customers/{customer_id}/summary")
    def customer_summary(customer_id: int) -> dict[str, Any]:
        with database.session() as db:
            customer = db.one("SELECT * FROM customers WHERE id = %s", [customer_id])
            if not customer:
                raise HTTPException(404, "Customer not found.")
            orders = db.all(
                "SELECT * FROM orders WHERE customer_id = %s AND status <> 'cancelled'",
                [customer_id],
            )
            # 3. The same total calculation as above, copied, with another query per order.
            spent = 0.0
            for order in orders:
                items = db.all("SELECT * FROM order_items WHERE order_id = %s", [order["id"]])
                for item in items:
                    spent += item["quantity"] * float(item["unit_price"])
        return {
            "id": customer["id"],
            "name": customer["name"],
            "orders": len(orders),
            "total_spent": round(spent, 2),
            # 4. Divides by zero for a customer without orders.
            "average_order": round(spent / len(orders), 2),
        }

    @app.get("/reports/top-products")
    def top_products(days: int = 30) -> list[dict[str, Any]]:
        # 5. Heavy, rarely changes, and calculated again for every request.
        with database.session() as db:
            return db.all(
                """
                SELECT p.id, p.name, sum(i.quantity) AS units,
                       sum(i.quantity * i.unit_price)::float8 AS revenue
                FROM orders o JOIN order_items i ON i.order_id = o.id
                JOIN products p ON p.id = i.product_id
                WHERE o.created_at >= now() - make_interval(days => %s) AND o.status <> 'cancelled'
                GROUP BY p.id ORDER BY revenue DESC, p.id LIMIT 10
                """,
                [days],
            )

    @app.post("/orders", status_code=201)
    def create_order(body: dict[str, Any]) -> dict[str, Any]:
        with database.session() as db:
            # 6. Unknown customers and products are not checked, so they crash.
            order = db.one(
                "INSERT INTO orders (customer_id) VALUES (%s) RETURNING *", [body["customer_id"]]
            )
            total = 0.0
            for item in body["items"]:
                product = db.one("SELECT * FROM products WHERE id = %s", [item["product_id"]])
                # 7. Checks, then writes: two buyers can both pass the check for the last item.
                if product["stock"] < item["quantity"]:
                    raise HTTPException(409, "Not enough stock.")
                db.all(
                    "UPDATE products SET stock = %s WHERE id = %s",
                    [product["stock"] - item["quantity"], item["product_id"]],
                )
                db.all(
                    "INSERT INTO order_items (order_id, product_id, quantity, unit_price)"
                    " VALUES (%s, %s, %s, %s)",
                    [order["id"], item["product_id"], item["quantity"], product["price"]],
                )
                total += item["quantity"] * float(product["price"])
        return {"id": order["id"], "status": order["status"], "total": total}

    return app
