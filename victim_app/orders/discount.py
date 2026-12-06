from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Union

router = APIRouter(prefix="/orders", tags=["orders"])


class DiscountRequest(BaseModel):
    product_id: str
    quantity: Union[int, str]  # Accepts both for backwards compat, but code expects int
    discount_percent: float = 0.0


def calculate_discount(quantity: int, discount_percent: float) -> float:
    """Calculate discount amount. Expects integer quantity."""
    base_price = 10.0
    return quantity * base_price * (discount_percent / 100)


@router.post("/discount")
async def apply_discount(request: DiscountRequest):
    """Apply discount to order. Crashes when quantity is string instead of int."""
    # Bug 2: Type drift - upstream sends quantity as string "3" instead of int 3
    # The calculate_discount function expects int, but gets string
    quantity = request.quantity
    discount_amount = calculate_discount(quantity, request.discount_percent)

    return {
        "product_id": request.product_id,
        "quantity": quantity,
        "discount_percent": request.discount_percent,
        "discount_amount": discount_amount,
        "status": "discount_applied"
    }