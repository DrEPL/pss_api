import requests
import time
import random
import string

BASE_URL = "http://localhost:8000"
USER_EMAIL = f"agent_{random.randint(1000, 9999)}@test.com"
USER_PASS = "securepassword123"

def print_step(step):
    print(f"\n--- {step} ---")

def run_e2e():
    print_step("1. Health Check")
    res = requests.get(f"{BASE_URL}/health")
    assert res.status_code == 200, f"Health check failed: {res.text}"
    assert res.json()["success"] is True
    print("Health check OK")

    print_step("2. Register & Login")
    res = requests.post(f"{BASE_URL}/auth/register", json={
        "email": USER_EMAIL,
        "username": USER_EMAIL,
        "password": USER_PASS,
        "full_name": "Test Agent",
        "agency_code": "TST001"
    })
    assert res.status_code in (201, 400), f"Register failed: {res.text}"
    
    res = requests.post(f"{BASE_URL}/auth/token", data={
        "username": USER_EMAIL,
        "password": USER_PASS
    })
    assert res.status_code == 200, f"Login failed: {res.text}"
    token = res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    print(f"Logged in as {USER_EMAIL}")

    print_step("3. Search Flights")
    res = requests.get(f"{BASE_URL}/flights/search", params={
        "origin": "CDG",
        "destination": "JFK",
        "date": "2024-12-15",
        "pax_count": 1
    }, headers=headers)
    assert res.status_code == 200, f"Flight search failed: {res.text}"
    response_data = res.json()
    assert response_data["success"] is True
    flights = response_data["data"]
    assert len(flights) > 0, "No flights found"
    flight_id = flights[0]["id"]
    print(f"Selected flight: {flights[0]['flight_number']} ({flight_id})")

    print_step("4. Create PNR")
    idempotency_key = "".join(random.choices(string.ascii_letters + string.digits, k=16))
    headers["Idempotency-Key"] = idempotency_key
    res = requests.post(f"{BASE_URL}/bookings", json={
        "passengers": [
            {
                "first_name": "John",
                "last_name": "Doe",
                "dob": "1990-01-01",
                "gender": "M",
                "passport_number": "AB1234567"
            }
        ],
        "segments": [
            {
                "flight_id": flight_id,
                "cabin_class": "ECONOMY",
                "fare_basis": "YFULL"
            }
        ],
        "contact_email": "john.doe@example.com",
        "contact_phone": "+1234567890"
    }, headers=headers)
    assert res.status_code == 201, f"Booking failed: {res.text}"
    response_data = res.json()
    assert response_data["success"] is True
    pnr_data = response_data["data"]
    pnr_code = pnr_data["pnr"]
    pax_id = pnr_data["passengers"][0]["id"]
    seg_id = pnr_data["segments"][0]["id"]
    print(f"PNR created: {pnr_code}")

    print_step("5. Assign Seat")
    res = requests.patch(f"{BASE_URL}/seats/assign", json={
        "pnr_code": pnr_code,
        "passenger_id": pax_id,
        "segment_id": seg_id,
        "seat_number": "12A"
    }, headers=headers)
    assert res.status_code == 200, f"Seat assignment failed: {res.text}"
    print("Seat assigned: 12A")

    print_step("6. Init Payment")
    res = requests.post(f"{BASE_URL}/payments/init", json={
        "pnr_code": pnr_code,
        "currency": "EUR"
    }, headers=headers)
    assert res.status_code == 200, f"Payment init failed: {res.text}"
    response_data = res.json()
    assert response_data["success"] is True
    payment_data = response_data["data"]
    intent_id = payment_data.get("payment_intent_id", "pi_test_12345")
    print(f"Payment initiated. Intent ID: {intent_id}")

    print_step("7. Simulate Stripe Webhook (Payment Succeeded)")
    # Since STRIPE_WEBHOOK_SECRET=whsec_YOUR_SECRET_HERE, signature is ignored
    webhook_payload = {
        "id": "evt_test_123",
        "type": "payment_intent.succeeded",
        "data": {
            "object": {
                "id": intent_id,
                "amount": 50000,
                "currency": "eur",
                "metadata": {
                    "pnr": pnr_code
                }
            }
        }
    }
    # Webhook does not need Auth headers
    res = requests.post(f"{BASE_URL}/payments/webhook", json=webhook_payload, headers={"Stripe-Signature": "t=123,v1=test"})
    assert res.status_code == 200, f"Webhook failed: {res.text}"
    print("Webhook triggered successfully")

    print_step("8. Verify PNR and Tickets")
    # Wait a bit for async tasks if any (webhook is synchronous in this code though)
    time.sleep(1)
    res = requests.get(f"{BASE_URL}/bookings/{pnr_code}", headers=headers)
    assert res.status_code == 200, f"Get PNR failed: {res.text}"
    response_data = res.json()
    assert response_data["success"] is True
    pnr_check = response_data["data"]
    print(f"PNR Status: {pnr_check['status']}")
    assert pnr_check["status"] == "CONFIRMED", f"PNR status should be CONFIRMED, got {pnr_check['status']}"

    # Check tickets
    res = requests.get(f"{BASE_URL}/tickets/{pnr_code}", headers=headers)
    assert res.status_code == 200, f"Get tickets failed: {res.text}"
    response_data = res.json()
    assert response_data["success"] is True
    tickets = response_data["data"]
    print(f"Tickets issued: {len(tickets)}")
    if len(tickets) > 0:
        print(f"Ticket number: {tickets[0]['ticket_number']}")
        print("End-to-End flow SUCCESSFUL! Tickets automatically issued.")
    else:
        print("PNR confirmed but tickets not yet issued automatically.")
        print("Let's try to manually issue tickets (Admin step)")
        res = requests.post(f"{BASE_URL}/tickets/issue/{pnr_code}", headers=headers)
        assert res.status_code == 200, f"Manual ticket issue failed: {res.text}"
        print(f"Manual ticket issuance: {res.json().get('data', res.json())}")

if __name__ == "__main__":
    try:
        run_e2e()
    except Exception as e:
        print(f"\nERROR: {e}")
