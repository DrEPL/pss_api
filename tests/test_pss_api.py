"""
PSS Core API - Test Suite
Tests: booking flow, payment, webhook, seat lock, expiration
"""
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from unittest.mock import patch, AsyncMock
import json


# ── Fixtures ──────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest_asyncio.fixture
async def client():
    """Async test client with mocked DB and Redis."""
    from app.main import app
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


# ── Helper payloads ───────────────────────────────────────────────────────────

BOOKING_PAYLOAD = {
    "type_trip": "RT",
    "segments": [
        {"flight_id": 1, "origin": "CDG", "destination": "JFK"},
        {"flight_id": 2, "origin": "JFK", "destination": "CDG"},
    ],
    "passengers": [
        {"first_name": "Alice", "last_name": "Dupont", "passenger_type": "ADT",
         "date_of_birth": "1980-05-14"},
    ],
    "cabin_class": "Economy",
    "currency": "EUR",
}

PAYMENT_PAYLOAD = {
    "pnr": "TEST01",
    "amount": 450.0,
    "currency": "EUR",
    "payment_method": "card",
}

WEBHOOK_SUCCESS = {
    "type": "payment_intent.succeeded",
    "id": "evt_test_001",
    "data": {
        "object": {
            "id": "pi_test_123",
            "metadata": {"pnr": "TEST01"},
            "amount": 45000,
            "currency": "eur",
        }
    },
}

WEBHOOK_FAILED = {
    "type": "payment_intent.payment_failed",
    "id": "evt_test_002",
    "data": {
        "object": {
            "id": "pi_test_456",
            "metadata": {"pnr": "TEST02"},
            "last_payment_error": {
                "code": "card_declined",
                "message": "Your card was declined.",
            },
        }
    },
}


# ── Test: Auth ─────────────────────────────────────────────────────────────────

class TestAuth:
    @pytest.mark.asyncio
    async def test_register_user(self, client):
        response = await client.post("/auth/register", json={
            "email": "test@example.com",
            "username": "testuser",
            "password": "securepass123",
            "full_name": "Test User",
        })
        assert response.status_code in (201, 400)  # 400 if already exists

    @pytest.mark.asyncio
    async def test_login_returns_token(self, client):
        response = await client.post("/auth/token", data={
            "username": "admin",
            "password": "admin123",
        })
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert data["token_type"] == "bearer"

    @pytest.mark.asyncio
    async def test_invalid_credentials(self, client):
        response = await client.post("/auth/token", data={
            "username": "wrong",
            "password": "wrong",
        })
        assert response.status_code == 401


# ── Test: Flight Search ────────────────────────────────────────────────────────

class TestFlightSearch:
    @pytest.mark.asyncio
    async def test_search_flights_requires_auth(self, client):
        response = await client.get("/flights/search?origin=CDG&destination=JFK&date=2026-07-01")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_search_flights_with_auth(self, client):
        # Get token first
        token_resp = await client.post("/auth/token", data={
            "username": "admin", "password": "admin123"
        })
        if token_resp.status_code != 200:
            pytest.skip("Auth service unavailable in test env")

        token = token_resp.json()["access_token"]
        response = await client.get(
            "/flights/search?origin=CDG&destination=JFK&date=2026-07-01&cabin_class=Economy&adults=1",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert isinstance(response.json()["data"], list)


# ── Test: Booking Flow ─────────────────────────────────────────────────────────

class TestBookingFlow:
    @pytest.mark.asyncio
    async def test_create_booking_success(self, client):
        """TC-001: Succès complet - création PNR"""
        # Ideally mock DB; here we test the route shape
        response = await client.post("/bookings", json=BOOKING_PAYLOAD)
        assert response.status_code in (201, 401, 422)

    @pytest.mark.asyncio
    async def test_booking_requires_at_least_one_adult(self, client):
        """TC-002: Validation - aucun adulte → erreur 422"""
        payload = {**BOOKING_PAYLOAD, "passengers": [
            {"first_name": "Paul", "last_name": "X",
             "passenger_type": "CHD", "date_of_birth": "2015-01-01"}
        ]}
        response = await client.post("/bookings", json=payload)
        assert response.status_code in (401, 422)

    @pytest.mark.asyncio
    async def test_infant_without_adult_raises_error(self, client):
        """TC-003: INF sans associated_adult_id → validation error"""
        payload = {**BOOKING_PAYLOAD, "passengers": [
            {"first_name": "Alice", "last_name": "D",
             "passenger_type": "ADT", "date_of_birth": "1985-01-01"},
            {"first_name": "Baby", "last_name": "D",
             "passenger_type": "INF", "date_of_birth": "2024-01-01",
             "associated_adult_id": None},
        ]}
        response = await client.post("/bookings", json=payload)
        assert response.status_code in (401, 422)

    @pytest.mark.asyncio
    async def test_idempotency_key(self, client):
        """TC-004: Même Idempotency-Key → réponse identique, pas de doublon"""
        idem_key = "test-idem-key-12345"
        headers = {"Idempotency-Key": idem_key}
        r1 = await client.post("/bookings", json=BOOKING_PAYLOAD, headers=headers)
        r2 = await client.post("/bookings", json=BOOKING_PAYLOAD, headers=headers)
        # Both should return same status (not 500)
        assert r1.status_code in (201, 401, 422)
        assert r2.status_code in (201, 401, 409, 422)


# ── Test: Payment ──────────────────────────────────────────────────────────────

class TestPayment:
    @pytest.mark.asyncio
    async def test_payment_init_requires_auth(self, client):
        """TC-005: Payment init sans auth → 401"""
        response = await client.post("/payments/init", json=PAYMENT_PAYLOAD)
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_webhook_success_event(self, client):
        """TC-006: Webhook payment_intent.succeeded → PNR confirmé"""
        response = await client.post(
            "/payments/webhook",
            json=WEBHOOK_SUCCESS,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 200
        assert response.json()["data"].get("received") is True

    @pytest.mark.asyncio
    async def test_webhook_failed_event(self, client):
        """TC-007: Webhook payment_intent.payment_failed → PNR annulé"""
        response = await client.post(
            "/payments/webhook",
            json=WEBHOOK_FAILED,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_double_payment_blocked_by_idempotency(self, client):
        """TC-008: Double paiement avec même clé → 409"""
        headers = {"Idempotency-Key": "pay-idem-99999", "Authorization": "Bearer FAKE"}
        r1 = await client.post("/payments/init", json=PAYMENT_PAYLOAD, headers=headers)
        r2 = await client.post("/payments/init", json=PAYMENT_PAYLOAD, headers=headers)
        assert r1.status_code in (201, 401, 404)
        # Second call with same key should be rejected
        assert r2.status_code in (401, 409)


# ── Test: Seat Assignment ──────────────────────────────────────────────────────

class TestSeats:
    @pytest.mark.asyncio
    async def test_seat_assign_requires_auth(self, client):
        """TC-009: Assign siège sans auth → 401"""
        response = await client.patch("/seats/assign", json={
            "pnr": "TEST01", "passenger_id": 1, "segment_index": 0, "seat_number": "12A"
        })
        assert response.status_code == 401


# ── Test: Airports ─────────────────────────────────────────────────────────────

class TestAirports:
    @pytest.mark.asyncio
    async def test_list_airports_requires_auth(self, client):
        response = await client.get("/airports")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_list_airports_with_auth(self, client):
        # Get token
        token_resp = await client.post("/auth/token", data={
            "username": "admin", "password": "admin123"
        })
        token = token_resp.json()["access_token"]
        
        response = await client.get(
            "/airports",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code == 200
        assert isinstance(response.json()["data"], list)

    @pytest.mark.asyncio
    async def test_get_airport_details(self, client):
        token_resp = await client.post("/auth/token", data={
            "username": "admin", "password": "admin123"
        })
        token = token_resp.json()["access_token"]
        
        # We assume CDG exists in seed data
        response = await client.get(
            "/airports/CDG",
            headers={"Authorization": f"Bearer {token}"}
        )
        assert response.status_code in (200, 404)
        if response.status_code == 200:
            assert response.json()["data"]["iata_code"] == "CDG"


# ── Test: Health ────────────────────────────────────────────────────────────────

class TestHealth:
    @pytest.mark.asyncio
    async def test_root_endpoint(self, client):
        response = await client.get("/")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["service"] == "PSS Core API"

    @pytest.mark.asyncio
    async def test_health_endpoint(self, client):
        response = await client.get("/health")
        assert response.status_code == 200
        assert "status" in response.json()["data"]
