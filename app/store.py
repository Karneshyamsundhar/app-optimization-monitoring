"""The store's queries and rules (the optimized version of baseline/main.py)."""

from typing import Any

from app.cache import Cache
from app.database import Database, Row, Session
from app.schemas import NewOrder, OrderFilter


class NotFoundError(Exception):
    pass


class OutOfStockError(Exception):
    pass


# The one definition of what an order looks like, shared by the list and by new orders.
# Items arrive with their order, so a page of 20 orders takes one query instead of 101.
ORDER_COLUMNS = """
    o.id, o.status, o.created_at,
    json_build_object('id', c.id, 'name', c.name, 'email', c.email) AS customer,
    d.items, d.total
"""
ORDER_JOINS = """
    JOIN customers c ON c.id = o.customer_id
    CROSS JOIN LATERAL (
        SELECT json_agg(
                   json_build_object('product', p.name, 'quantity', i.quantity,
                                     'unit_price', i.unit_price::float8) ORDER BY i.id
               ) AS items,
               sum(i.quantity * i.unit_price)::float8 AS total
        FROM order_items i JOIN products p ON p.id = i.product_id
        WHERE i.order_id = o.id
    ) d
"""


class Store:
    def __init__(self, database: Database, cache: Cache):
        self._database = database
        self._cache = cache

    def list_orders(self, query: OrderFilter) -> dict[str, Any]:
        where, params = ["true"], {}
        if query.email:
            where.append(
                "o.customer_id = (SELECT id FROM customers WHERE lower(email) = lower(%(email)s))"
            )
            params["email"] = query.email
        if query.status:
            where.append("o.status = %(status)s")
            params["status"] = query.status
        # Read one extra row to learn if there is a next page, instead of counting them all.
        params |= {"limit": query.page_size + 1, "offset": (query.page - 1) * query.page_size}

        # Pick the page first, then load details for those rows only.
        sql = f"""
            WITH page AS (
                SELECT * FROM orders o WHERE {" AND ".join(where)}
                ORDER BY created_at DESC, id DESC LIMIT %(limit)s OFFSET %(offset)s
            )
            SELECT {ORDER_COLUMNS} FROM page o {ORDER_JOINS}
            ORDER BY o.created_at DESC, o.id DESC
        """
        with self._database.session() as db:
            orders = db.all(sql, params)
        return {
            "orders": orders[: query.page_size],
            "page": query.page,
            "has_more": len(orders) > query.page_size,
        }

    def customer_summary(self, customer_id: int) -> dict[str, Any]:
        return self._cache.get_or_load(
            f"summary:{customer_id}", lambda: self._load_summary(customer_id)
        )

    def _load_summary(self, customer_id: int) -> Row:
        with self._database.session() as db:
            row = db.one(
                """
                SELECT c.id, c.name, count(o.id) AS orders,
                       coalesce(sum(t.total), 0)::float8 AS total_spent,
                       coalesce(round(avg(t.total), 2), 0)::float8 AS average_order
                FROM customers c
                LEFT JOIN orders o ON o.customer_id = c.id AND o.status <> 'cancelled'
                LEFT JOIN LATERAL (
                    SELECT sum(quantity * unit_price) AS total
                    FROM order_items WHERE order_id = o.id
                ) t ON true
                WHERE c.id = %s GROUP BY c.id
                """,
                [customer_id],
            )
        if row is None:
            raise NotFoundError("Customer not found.")
        return row

    def top_products(self, days: int) -> list[Row]:
        return self._cache.get_or_load(
            f"top-products:{days}", lambda: self._load_top_products(days)
        )

    def _load_top_products(self, days: int) -> list[Row]:
        with self._database.session() as db:
            return db.all(
                """
                SELECT p.id, p.name, s.units, s.revenue::float8 AS revenue
                FROM (
                    SELECT i.product_id, sum(i.quantity) AS units,
                           sum(i.quantity * i.unit_price) AS revenue
                    FROM orders o JOIN order_items i ON i.order_id = o.id
                    WHERE o.created_at >= now() - make_interval(days => %s)
                      AND o.status <> 'cancelled'
                    GROUP BY i.product_id ORDER BY revenue DESC, i.product_id LIMIT 10
                ) s JOIN products p ON p.id = s.product_id
                ORDER BY s.revenue DESC, p.id
                """,
                [days],
            )

    def create_order(self, order: NewOrder) -> Row:
        with self._database.session() as db:
            if not db.one("SELECT 1 FROM customers WHERE id = %s", [order.customer_id]):
                raise NotFoundError("Customer not found.")
            prices = self._take_stock(db, order)
            order_id = db.one(
                "INSERT INTO orders (customer_id) VALUES (%s) RETURNING id", [order.customer_id]
            )["id"]
            db.all(
                """
                INSERT INTO order_items (order_id, product_id, quantity, unit_price)
                SELECT %s, * FROM unnest(%s::int[], %s::int[], %s::numeric[])
                """,
                [
                    order_id,
                    [item.product_id for item in order.items],
                    [item.quantity for item in order.items],
                    prices,
                ],
            )
            created = db.one(
                f"SELECT {ORDER_COLUMNS} FROM orders o {ORDER_JOINS} WHERE o.id = %s", [order_id]
            )
        # After the commit: the customer's cached totals are now out of date.
        self._cache.delete(f"summary:{order.customer_id}")
        return created

    @staticmethod
    def _take_stock(db: Session, order: NewOrder) -> list[Any]:
        """Check and reduce the stock in one statement, so two buyers cannot take the last item."""
        prices = []
        for item in order.items:
            row = db.one(
                """
                UPDATE products SET stock = stock - %(quantity)s
                WHERE id = %(product_id)s AND stock >= %(quantity)s RETURNING price
                """,
                item.model_dump(),
            )
            if row is None:
                if db.one("SELECT 1 FROM products WHERE id = %s", [item.product_id]):
                    raise OutOfStockError(f"Not enough stock for product {item.product_id}.")
                raise NotFoundError(f"Product {item.product_id} not found.")
            prices.append(row["price"])
        return prices
