from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

Id = Annotated[int, Field(ge=1, le=2_147_483_647)]
Status = Literal["pending", "shipped", "delivered", "cancelled"]


class OrderFilter(BaseModel):
    email: str | None = Field(default=None, max_length=200)
    status: Status | None = None
    page: int = Field(default=1, ge=1, le=1000)
    page_size: int = Field(default=20, ge=1, le=100)


class NewItem(BaseModel):
    product_id: Id
    quantity: int = Field(ge=1, le=1000)


class NewOrder(BaseModel):
    customer_id: Id
    items: list[NewItem] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def merge_repeated_products(self) -> "NewOrder":
        """The same product twice becomes one line, sorted so that locks are taken in order."""
        totals: dict[int, int] = {}
        for item in self.items:
            totals[item.product_id] = totals.get(item.product_id, 0) + item.quantity
        self.items = [NewItem(product_id=p, quantity=q) for p, q in sorted(totals.items())]
        return self
