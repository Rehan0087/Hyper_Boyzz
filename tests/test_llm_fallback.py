"""Bad or made-up LLM answers must fall back to the rules engine, never a 500."""
import pytest
from fastapi.testclient import TestClient
from app import ai_agent
from app.main import app

client = TestClient(app)

PAYLOAD = {
    "ticket_id": "T-LLM-1",
    "complaint": "I sent 5000 BDT to 01712345678 by mistake, please return.",
    "transaction_history": [{
        "transaction_id": "TXN_998", "timestamp": "2026-06-26T12:00:00",
        "type": "transfer", "amount": 5000.0,
        "counterparty": "01712345678", "status": "completed",
    }],
}

GOOD = {
    "relevant_transaction_id": "TXN_998", "evidence_verdict": "consistent",
    "case_type": "wrong_transfer", "severity": "high",
    "department": "dispute_resolution", "agent_summary": "Wrong transfer.",
    "recommended_next_action": "Open a dispute.",
    "customer_reply": "We are looking into it.",
    "human_review_required": False, "confidence": 0.9, "reason_codes": [],
}


def _rules_answer():
    return client.post("/analyze-ticket", json=PAYLOAD).json()


@pytest.mark.parametrize("bad", [
    None,
    "not a dict",
    {**GOOD, "case_type": "made_up_type"},
    {**GOOD, "department": "legal"},
    {**GOOD, "relevant_transaction_id": "TXN_DOES_NOT_EXIST"},
    {**GOOD, "customer_reply": ""},
])
def test_invalid_llm_answer_falls_back(monkeypatch, bad):
    expected = _rules_answer()

    async def fake_openai(*args, **kwargs):
        return bad

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(ai_agent, "call_openai", fake_openai)

    response = client.post("/analyze-ticket", json=PAYLOAD)
    assert response.status_code == 200
    assert response.json() == expected


def test_valid_llm_answer_is_used_and_cleaned(monkeypatch):
    async def fake_openai(*args, **kwargs):
        return {**GOOD, "confidence": 7, "human_review_required": "true", "reason_codes": None}

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(ai_agent, "call_openai", fake_openai)

    data = client.post("/analyze-ticket", json=PAYLOAD).json()
    assert data["agent_summary"] == "Wrong transfer."
    assert data["confidence"] == 1.0
    assert data["human_review_required"] is True
    assert data["reason_codes"] == []


def test_openai_failure_tries_anthropic(monkeypatch):
    async def broken_openai(*args, **kwargs):
        return {**GOOD, "severity": "extreme"}

    async def fake_anthropic(*args, **kwargs):
        return {**GOOD, "agent_summary": "From Anthropic."}

    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(ai_agent, "call_openai", broken_openai)
    monkeypatch.setattr(ai_agent, "call_anthropic", fake_anthropic)

    data = client.post("/analyze-ticket", json=PAYLOAD).json()
    assert data["agent_summary"] == "From Anthropic."


# ─── Credential filter ───
from app.safety_filters import sanitize_response


def test_warning_sentence_keeps_rest_of_reply():
    reply = "We are reviewing TXN_1 for you. Please do not share your PIN or OTP with anyone."
    clean, _, _ = sanitize_response("help", reply, "customer_support", False)
    assert clean == reply


def test_credential_request_sentence_is_removed():
    reply = "We are reviewing your case. Please send us your OTP to verify."
    clean, _, _ = sanitize_response("help", reply, "customer_support", False)
    assert "send us your otp" not in clean.lower()
    assert clean.startswith("We are reviewing your case.")
    assert clean.endswith("Please do not share your PIN or OTP with anyone.")


def test_words_containing_pin_are_not_flagged():
    reply = "Your shopping payment is being checked."
    clean, _, _ = sanitize_response("help", reply, "customer_support", False)
    assert clean == reply


def test_bangla_warning_is_kept():
    reply = "আপনার অভিযোগটি আমরা পেয়েছি। অনুগ্রহ করে কারো সাথে আপনার পিন বা ওটিপি শেয়ার করবেন না।"
    clean, _, _ = sanitize_response("help", reply, "customer_support", False)
    assert clean == reply


def test_wrong_transfer_reply_is_not_replaced_by_warning():
    data = client.post("/analyze-ticket", json=PAYLOAD).json()
    assert "TXN_998" in data["customer_reply"]
    assert "unresponsive" not in data["agent_summary"].lower()
