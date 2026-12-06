import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_discount_valid_int():
    """Valid discount with integer quantity should work."""
    response = client.post("/orders/discount", json={
        "product_id": "prod_123",
        "quantity": 5,
        "discount_percent": 10.0
    })
    assert response.status_code == 200
    data = response.json()
    assert data["quantity"] == 5
    assert data["discount_amount"] == 5.0  # 5 * 10 * 0.10


def test_discount_zero_percent():
    """Zero discount should work."""
    response = client.post("/orders/discount", json={
        "product_id": "prod_456",
        "quantity": 3,
        "discount_percent": 0.0
    })
    assert response.status_code == 200
    assert response.json()["discount_amount"] == 0.0


def test_discount_large_quantity():
    """Large quantity should work."""
    response = client.post("/orders/discount", json={
        "product_id": "prod_789",
        "quantity": 100,
        "discount_percent": 25.0
    })
    assert response.status_code == 200
    data = response.json()
    assert data["quantity"] == 100
    assert data["discount_amount"] == 250.0  # 100 * 10 * 0.25