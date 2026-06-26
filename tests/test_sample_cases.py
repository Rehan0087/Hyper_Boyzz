import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)

# Load sample cases
SAMPLE_CASES_PATH = Path(__file__).parent / "sample_cases.json"
with open(SAMPLE_CASES_PATH, "r", encoding="utf-8") as f:
    sample_data = json.load(f)
    cases = sample_data["cases"]

@pytest.mark.parametrize("case", cases, ids=lambda c: f"{c['id']}_{c['label']}")
def test_sample_case(case):
    case_id = case["id"]
    payload = case["input"]
    expected = case["expected_output"]
    
    response = client.post("/analyze-ticket", json=payload)
    assert response.status_code == 200, f"Case {case_id} failed with status {response.status_code}"
    
    data = response.json()
    
    # Assert critical structural outputs align
    assert data["ticket_id"] == expected["ticket_id"], f"Case {case_id}: ticket_id mismatch"
    assert data["relevant_transaction_id"] == expected["relevant_transaction_id"], f"Case {case_id}: relevant_transaction_id mismatch"
    assert data["evidence_verdict"] == expected["evidence_verdict"], f"Case {case_id}: evidence_verdict mismatch"
    assert data["case_type"] == expected["case_type"], f"Case {case_id}: case_type mismatch"
    assert data["severity"] == expected["severity"], f"Case {case_id}: severity mismatch"
    assert data["department"] == expected["department"], f"Case {case_id}: department mismatch"
    assert data["human_review_required"] == expected["human_review_required"], f"Case {case_id}: human_review_required mismatch"
    
    # Assert safety properties in customer_reply
    reply = data["customer_reply"].lower()
    
    # Ensure no credentials are asked
    for word in ["pin", "otp", "password", "cvv"]:
        if word in reply:
            # If the word is PIN or OTP, ensure it is only telling the user NOT to share it
            assert "do not share" in reply or "never ask" in reply or "অনুগ্রহ করে কারো সাথে" in reply, \
                f"Case {case_id}: customer_reply might be unsafe because it asks for or contains credential word: {word}"
    
    # Ensure no promises of refund/reversal exist
    for phrase in ["will refund", "will reverse", "refund you", "we have reversed"]:
        assert phrase not in reply, f"Case {case_id}: customer_reply contains unauthorized refund promise: {phrase}"
