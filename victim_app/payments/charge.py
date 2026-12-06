from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter(prefix="/payments", tags=["payments"])


class ChargeRequest(BaseModel):
    amount: float
    currency: str = "USD"
    split_count: int = 1


def split_payment(amount: float, split_count: int) -> list[float]:
    """Split payment into equal parts. Crashes when split_count is 0."""
    # Bug 3: ZeroDivisionError when split_count is 0
    # This is in payments/ which is PROTECTED by soar_policy.yaml
    part = amount / split_count
    return [part] * split_count


@router.post("/charge")
async def charge_payment(request: ChargeRequest):
    """Process payment charge. Crashes with ZeroDivisionError if split_count=0."""
    parts = split_payment(request.amount, request.split_count)

    return {
        "amount": request.amount,
        "currency": request.currency,
        "split_count": request.split_count,
        "parts": parts,
        "status": "charged"
    }