"""Create and fill the database: python -m db.setup [--orders 200000] [--no-indexes] [--if-empty]"""

import argparse
from pathlib import Path

import psycopg

from app.config import get_settings

HERE = Path(__file__).parent

SEED = """
SELECT setseed(0.42);
INSERT INTO customers (name, email)
SELECT 'Customer ' || n, 'customer' || n || '@example.com'
FROM generate_series(1, %(customers)s) AS n;

INSERT INTO products (name, price, stock)
SELECT 'Product ' || n, round((5 + random() * 495)::numeric, 2), 1000000
FROM generate_series(1, 2000) AS n;

INSERT INTO orders (customer_id, status, created_at)
SELECT 1 + floor(random() * %(customers)s)::int,
       (ARRAY['pending', 'shipped', 'delivered', 'cancelled'])[1 + floor(random() * 4)::int],
       now() - random() * interval '365 days'
FROM generate_series(1, %(orders)s);

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT o.id, p.id, 1 + floor(random() * 5)::int, p.price
FROM (
    SELECT id, 1 + floor(random() * 2000)::int AS product_id
    FROM orders CROSS JOIN generate_series(1, 3)
) AS o
JOIN products AS p ON p.id = o.product_id;
"""


def create_schema(db: psycopg.Connection) -> None:
    db.execute("DROP TABLE IF EXISTS order_items, orders, products, customers")
    db.execute((HERE / "schema.sql").read_text())


def create_indexes(db: psycopg.Connection) -> None:
    db.execute((HERE / "indexes.sql").read_text())


def seed(db: psycopg.Connection, orders: int) -> None:
    # The client-side cursor allows several statements with parameters in one call.
    psycopg.ClientCursor(db).execute(SEED, {"customers": max(orders // 10, 1), "orders": orders})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orders", type=int, default=200_000)
    parser.add_argument("--no-indexes", action="store_true")
    parser.add_argument("--if-empty", action="store_true", help="keep an existing database")
    args = parser.parse_args()

    with psycopg.connect(get_settings().database_url, autocommit=True) as db:
        exists = db.execute("SELECT to_regclass('order_items')").fetchone()[0]
        if exists and args.if_empty:
            print("The database already exists.")
            return
        with db.transaction():
            create_schema(db)
            seed(db, args.orders)
            if not args.no_indexes:
                create_indexes(db)
        db.execute("VACUUM ANALYZE")
    print(f"Created {args.orders:,} orders.")


if __name__ == "__main__":
    main()
