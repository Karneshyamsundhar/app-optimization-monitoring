"""Simulated shoppers and staff. The mix is mostly reads, with some new orders."""

import os
import random

from locust import HttpUser, between, events, task

CUSTOMERS = 20_000
REGULARS = 200


def random_customer() -> int:
    # A few customers are far more active than the rest, as in most real shops.
    return random.randint(1, REGULARS if random.random() < 0.8 else CUSTOMERS)


class StoreUser(HttpUser):
    wait_time = between(0.1, 0.3)

    @task(4)
    def customer_orders(self):
        self.client.get(
            "/orders",
            params={"email": f"customer{random_customer()}@example.com"},
            name="Orders by customer",
        )

    @task(2)
    def recent_orders(self):
        self.client.get(
            "/orders",
            params={"status": "pending", "page": random.randint(1, 5)},
            name="Orders by status",
        )

    @task(3)
    def summary(self):
        self.client.get(f"/customers/{random_customer()}/summary", name="Customer summary")

    @task(2)
    def top_products(self):
        self.client.get("/reports/top-products", params={"days": 30}, name="Top products")

    @task(1)
    def place_order(self):
        products = random.sample(range(1, 2001), 2)
        self.client.post(
            "/orders",
            json={
                "customer_id": random_customer(),
                "items": [{"product_id": p, "quantity": 1} for p in products],
            },
            name="Place an order",
        )


@events.quitting.add_listener
def check_limits(environment, **_):
    """With MAX_P95_MS set, a slow or failing run exits with an error. CI uses this."""
    limit = os.getenv("MAX_P95_MS")
    if not limit:
        return
    total = environment.stats.total
    p95 = total.get_response_time_percentile(0.95)
    if total.num_requests == 0 or total.num_failures or p95 > float(limit):
        print(f"Limit exceeded: p95 {p95} ms, {total.num_failures} failures")
        environment.process_exit_code = 1
