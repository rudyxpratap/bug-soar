from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional

router = APIRouter(prefix="/orders", tags=["orders"])


class OrderReceipt(BaseModel):
    order_id: str
    items: list[dict]
    pricing: Optional[dict] = None  # Can be null for free orders


@router.post("/receipt")
async def create_receipt(order: OrderReceipt):
    """Generate receipt for an order. Crashes when pricing is null on free orders."""
    # Bug 1: Accesses order.pricing["currency"] without guarding for null pricing
    currency = order.pricing["currency"]
    total = order.pricing.get("total", 0)

    return {
        "order_id": order.order_id,
        "currency": currency,
        "total": total,
        "items_count": len(order.items),
        "status": "receipt_generated"
    }