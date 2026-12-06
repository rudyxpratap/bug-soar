import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_receipt_valid():
    """Valid receipt with pricing should work."""
    response = client.post("/orders/receipt", json={
        "order_id": "ord_123",
        "items": [{"sku": "A", "qty": 1}],
        "pricing": {"currency": "USD", "total": 100.0}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["currency"] == "USD"
    assert data["total"] == 100.0


def test_receipt_free_order_with_pricing():
    """Free order with zero pricing should work."""
    response = client.post("/orders/receipt", json={
        "order_id": "ord_456",
        "items": [{"sku": "B", "qty": 1}],
        "pricing": {"currency": "USD", "total": 0.0}
    })
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 0.0


def test_receipt_minimal_fields():
    """Minimal required fields should work."""
    response = client.post("/orders/receipt", json={
        "order_id": "ord_789",
        "items": [],
        "pricing": {"currency": "EUR", "total": 50.0}
    })
    assert response.status_code == 200
    assert response.json()["currency"] == "EUR"