import pytest
from fastapi.testclient import TestClient
from main import app

client = TestClient(app)


def test_charge_valid():
    """Valid charge with split_count=1 should work."""
    response = client.post("/payments/charge", json={
        "amount": 100.0,
        "currency": "USD",
        "split_count": 1
    })
    assert response.status_code == 200
    data = response.json()
    assert data["amount"] == 100.0
    assert data["split_count"] == 1
    assert data["parts"] == [100.0]


def test_charge_split():
    """Charge with split_count > 1 should work."""
    response = client.post("/payments/charge", json={
        "amount": 100.0,
        "currency": "EUR",
        "split_count": 4
    })
    assert response.status_code == 200
    data = response.json()
    assert data["split_count"] == 4
    assert len(data["parts"]) == 4
    assert all(p == 25.0 for p in data["parts"])


def test_charge_different_currency():
    """Different currency should work."""
    response = client.post("/payments/charge", json={
        "amount": 50.0,
        "currency": "GBP",
        "split_count": 2
    })
    assert response.status_code == 200
    data = response.json()
    assert data["currency"] == "GBP"
    assert data["parts"] == [25.0, 25.0]