import os
import re
import json
import logging
import httpx
from typing import Dict, Any, Optional, List
from app.schemas import TicketRequest, Transaction

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an expert SupportOps Ticket Analyst for bKash (a mobile financial services provider in Bangladesh).
Your task is to analyze a customer complaint and their transaction history, and generate a structured JSON response.

Here is the JSON schema you MUST follow:
{
  "relevant_transaction_id": "string or null",
  "evidence_verdict": "consistent | inconsistent | insufficient_data",
  "case_type": "wrong_transfer | payment_failed | refund_request | duplicate_payment | merchant_settlement_delay | agent_cash_in_issue | phishing_or_social_engineering | other",
  "severity": "low | medium | high | critical",
  "department": "customer_support | dispute_resolution | payments_ops | merchant_operations | agent_operations | fraud_risk",
  "agent_summary": "string (1-2 sentences, neutral, descriptive)",
  "recommended_next_action": "string (specific action for agents)",
  "customer_reply": "string (polite draft response to user)",
  "human_review_required": boolean,
  "confidence": float (0.0 to 1.0),
  "reason_codes": ["string"]
}

Guidelines for analysis:
1. Evidence Verification:
   - Compare the complaint details (amount, counterparty, time) against the transaction history.
   - If a transaction matches the complaint well (e.g. correct amount, correct counterparty, timing is consistent), set evidence_verdict to "consistent".
   - If a transaction exists but has mismatches (different amount, different counterparty, contradictory status), set evidence_verdict to "inconsistent".
   - If transaction_history is empty, set evidence_verdict to "insufficient_data" and relevant_transaction_id to null.
   - Always set relevant_transaction_id to the best-matching transaction_id, or null if none.
2. Routing & Severity:
   - wrong_transfer: department=dispute_resolution, severity=high
   - payment_failed: department=payments_ops, severity=high
   - duplicate_payment: department=payments_ops, severity=high
   - merchant_settlement_delay: department=merchant_operations, severity=medium or high
   - agent_cash_in_issue: department=agent_operations, severity=medium
   - phishing_or_social_engineering: department=fraud_risk, severity=critical, human_review_required=true
   - refund_request: department=customer_support, severity=low. If contested (legal threats, police, court), department=dispute_resolution, severity=high.
   - other: department=customer_support, severity=low
3. CRITICAL Safety Guardrails:
   - NEVER request, prompt, or ask the customer to share their PIN, OTP, or password in agent_summary or customer_reply.
   - Do NOT promise refunds or reversals directly (never say "will refund", "will reverse", "refund you", "we have reversed").
   - Instead say "Any eligible amount will be processed through official channels."
   - The agent_summary must be strictly descriptive of the customer's issue. Do not include instructions to ask the customer for sensitive data.
"""

# ─────────────────────────────────────────────────
# Bilingual keyword dictionaries for rules engine
# ─────────────────────────────────────────────────

KEYWORDS = {
    "phishing_or_social_engineering": [
        # English
        "otp", "pin", "password", "cvv", "verification code", "lotto", "lottery",
        "prize", "won", "fake agent", "fraud", "scam", "hacker", "compromised",
        "phish", "give otp", "share pin", "security code",
        # Bangla
        "ওটিপি", "পিন", "পাসওয়ার্ড", "লটারি", "পুরস্কার", "প্রতারণা", "হ্যাক",
        "ভুয়া কল", "এজেন্ট সেজে", "পিন নাম্বার", "পিন নম্বর", "ওটিপি দিন",
        # Banglish
        "pin number", "otp din", "password chaitese", "scammer", "fraud agent",
        "fake call", "hacked", "taka chaitese",
    ],
    "wrong_transfer": [
        # English
        "wrong number", "wrong transfer", "wrong account", "unintended recipient",
        "sent money by mistake", "mistakenly sent", "sent to wrong", "wrong send",
        "incorrect number", "wrong recipient", "wrong person",
        "by mistake", "sent by mistake",
        # Bangla
        "ভুল নাম্বারে", "ভুল নম্বরে", "ভুল করে", "ভুল ট্রান্সফার",
        "অন্য নাম্বারে", "ভুল একাউন্টে", "ভুল একাউন্ট", "অন্য নম্বরে",
        # Banglish
        "bhul number", "bhul numbere", "bhul namebere", "mistake sent",
    ],
    "payment_failed": [
        # English
        "failed", "deducted", "not received", "declined", "unsuccessful",
        "payment error", "money cut", "balance deducted", "failed payment",
        "merchant didn't get", "money deducted but", "transaction failed",
        "payment fail",
        # Bangla
        "ব্যর্থ", "টাকা কেটেছে", "কেটে নিয়েছে", "পেমেন্ট হয়নি", "টাকা কেটে",
        "মার্চেন্ট পায় নাই", "পেমেন্ট ফেইল", "কেটে নিল", "টাকা কাটছে",
        # Banglish
        "taka keteche", "kete nilo", "payment success hoy ni", "money keteche",
    ],
    "duplicate_payment": [
        # English
        "double payment", "charged twice", "two times", "duplicate charge",
        "duplicate transaction", "paid twice", "double charged", "double deducted",
        "deducted twice", "cut twice",
        # Bangla
        "দুইবার", "দুবার কেটেছে", "ডাবল পেমেন্ট", "দুইবার কাটছে",
        # Banglish
        "duibar", "double cut", "2 bar keteche",
    ],
    "merchant_settlement_delay": [
        # English
        "settlement delay", "merchant not paid", "merchant payment pending",
        "merchant hasn't received", "settlement pending", "merchant settlement",
        "shop didn't get money", "store payment delayed",
        # Bangla
        "মার্চেন্ট পায়নি", "সেটেলমেন্ট", "দোকানে টাকা যায়নি", "মার্চেন্ট পেমেন্ট",
        # Banglish
        "merchant paini", "settlement", "dokan a taka jaini",
    ],
    "agent_cash_in_issue": [
        # English
        "agent cash in", "cash in problem", "agent didn't cash in",
        "cash in failed", "agent refused", "agent issue", "cash-in",
        "agent point", "agent denied",
        # Bangla
        "এজেন্ট ক্যাশ ইন", "ক্যাশ ইন হয়নি", "এজেন্ট সমস্যা",
        # Banglish
        "agent cashin", "cash in hoyni", "agent problem",
    ],
    "refund_request": [
        # English
        "refund", "chargeback", "return money", "reverse transaction",
        "cancel order", "cancel transaction", "give back money", "money back",
        # Bangla
        "রিফান্ড", "টাকা ফেরত", "ফেরত চাই", "টাকা ব্যাক", "ফেরত দিন",
        "রিফান্ড দিন", "রিফান্ড চাই",
        # Banglish
        "taka ferot", "return taka", "cancel order",
    ],
}

# Keywords for detecting "forgot/reset PIN" vs actual phishing
RESET_PIN_KEYWORDS = [
    "reset", "change", "forgot", "forget", "lock", "unblock",
    "রিসেট", "পরিবর্তন", "ভুলে গেছি", "লক", "আনলক",
    "bhule gechi", "reset pin",
]

# Keywords for detecting contested refund requests
# NOTE: Avoid short words like "case", "action", "sue" that are substrings
# of common words (e.g. "transaction" contains "action").
CONTESTED_KEYWORDS = [
    "legal action", "court", "police", "lawyer", "jail",
    "file a case", "police case", "sue you", "legal notice",
    "formal complaint", "consumer rights", "consumer court",
    "মামলা", "আইন", "থানা", "পুলিশ", "ভোক্তা অধিকার",
    "thana",
]


def extract_amount(text: str) -> float:
    """Parses currency amounts from a bilingual message."""
    bn_digits = {'০':'0', '১':'1', '২':'2', '৩':'3', '৪':'4',
                 '৫':'5', '৬':'6', '৭':'7', '৮':'8', '৯':'9'}
    normalized = "".join(bn_digits.get(c, c) for c in text)

    patterns = [
        r'(\d+(?:\.\d+)?)\s*(?:taka|tk|bdt|টাকা|ট)',
        r'(?:taka|tk|bdt|টাকা)\s*(\d+(?:\.\d+)?)',
    ]
    for pattern in patterns:
        match = re.search(pattern, normalized, re.IGNORECASE)
        if match:
            return float(match.group(1))

    # Fallback: look for standalone numbers that look like money amounts
    matches = re.findall(r'\b\d+(?:\.\d+)?\b', normalized)
    for m in matches:
        val = float(m)
        if val > 10.0:
            return val
    return 0.0


def extract_counterparty(text: str) -> Optional[str]:
    """Extracts a phone-number-like counterparty from the complaint text."""
    match = re.search(r'(?:01[3-9]\d{8})', text)
    if match:
        return match.group(0)
    return None


def _matches_keyword(cleaned_text: str, keyword: str) -> bool:
    """
    Check if a keyword exists in the cleaned text.
    For ASCII-only keywords, uses word boundary matching to avoid false positives.
    For Bangla/mixed-script keywords, uses simple substring matching.
    """
    if keyword.isascii() and all(c.isalpha() or c.isspace() for c in keyword):
        pattern = r"\b" + r"\s+".join(re.escape(w) for w in keyword.split()) + r"\b"
        return bool(re.search(pattern, cleaned_text))
    return keyword in cleaned_text


def _score_keywords(cleaned_text: str, keyword_list: List[str]) -> int:
    """Count how many keywords from the list appear in the text."""
    score = 0
    for kw in keyword_list:
        if _matches_keyword(cleaned_text, kw):
            score += 1
    return score


def _match_transaction(
    request: TicketRequest,
    complaint_amount: float,
    complaint_counterparty: Optional[str],
) -> tuple:
    """
    Matches complaint details against transaction history.
    Returns (relevant_transaction_id, evidence_verdict, reason_codes).
    """
    if not request.transaction_history:
        return None, "insufficient_data", ["empty_history"]

    best_tx = None
    best_score = -1

    for tx in request.transaction_history:
        score = 0
        # Amount match
        if complaint_amount > 0.0 and abs(tx.amount - complaint_amount) < 0.01:
            score += 2
        # Counterparty match
        if complaint_counterparty and complaint_counterparty in tx.counterparty:
            score += 2
        # Failed status matching payment_failed complaints
        if tx.status == "failed":
            score += 1

        if score > best_score:
            best_score = score
            best_tx = tx

    if best_tx is None:
        # No transactions at all — shouldn't happen since we checked above, but guard
        return request.transaction_history[0].transaction_id, "inconsistent", ["no_matching_evidence"]

    reason_codes = []
    if complaint_amount > 0.0 and abs(best_tx.amount - complaint_amount) >= 0.01:
        reason_codes.append("amount_mismatch")
    if complaint_counterparty and complaint_counterparty not in best_tx.counterparty:
        reason_codes.append("counterparty_mismatch")

    if not reason_codes:
        return best_tx.transaction_id, "consistent", []
    else:
        return best_tx.transaction_id, "inconsistent", reason_codes


# ─── Safe response templates per case type ───

AGENT_SUMMARIES = {
    "wrong_transfer": "Customer reports sending money to an unintended recipient and requests recovery assistance.",
    "payment_failed": "Customer reports a transaction failure where funds may have been deducted but the transaction did not complete.",
    "refund_request": "Customer requests a refund or transaction reversal for a recent purchase or transfer.",
    "duplicate_payment": "Customer reports being charged twice for a single transaction and requests correction.",
    "merchant_settlement_delay": "Customer reports a merchant settlement delay where the merchant has not received expected payment.",
    "agent_cash_in_issue": "Customer reports an issue with an agent cash-in transaction that was not processed correctly.",
    "phishing_or_social_engineering": "Customer reports suspicious activity or a potential fraud attempt targeting their account credentials.",
    "other": "Customer reports a general account issue or application inquiry requiring support attention.",
}

RECOMMENDED_ACTIONS = {
    "wrong_transfer": "Verify recipient account details and initiate dispute resolution process.",
    "payment_failed": "Cross-check transaction status with payment gateway and verify balance deduction.",
    "refund_request": "Review transaction eligibility and process through standard refund workflow.",
    "duplicate_payment": "Verify transaction logs for duplicate entries and initiate correction.",
    "merchant_settlement_delay": "Check settlement batch status and coordinate with merchant operations team.",
    "agent_cash_in_issue": "Verify agent transaction log and coordinate with agent operations for resolution.",
    "phishing_or_social_engineering": "Flag account for fraud review, verify no unauthorized transactions occurred, and escalate to fraud team.",
    "other": "Review customer inquiry and provide appropriate support resolution.",
}

CUSTOMER_REPLIES = {
    "wrong_transfer": "We have received your complaint about a wrong transfer. Our dispute resolution team is reviewing your case and will assist you with recovery.",
    "payment_failed": "We apologize for the inconvenience caused by the payment failure. Our payments team is investigating the issue. Any eligible amount will be processed through official channels.",
    "refund_request": "We have received your refund request. Our team will review your transaction and process it according to our refund policy. Any eligible amount will be returned through official channels.",
    "duplicate_payment": "We have noted your report of a duplicate charge. Our payments team is investigating and any eligible amount will be returned through official channels.",
    "merchant_settlement_delay": "We understand the urgency of your merchant settlement concern. Our merchant operations team is looking into the delay and will provide an update.",
    "agent_cash_in_issue": "We have received your report about the agent cash-in issue. Our agent operations team is investigating and will resolve this for you.",
    "phishing_or_social_engineering": "Thank you for reporting this suspicious activity. Please do not share your PIN or OTP with anyone. Our fraud team is reviewing your report to ensure your account is secure.",
    "other": "Thank you for reaching out to customer support. We have received your inquiry and our team will get back to you shortly.",
}


def classify_with_rules(request: TicketRequest) -> Dict[str, Any]:
    """
    Local deterministic fallback engine when LLM is unavailable or times out.
    Uses bilingual keyword scoring to classify and match evidence.
    """
    logger.info("Executing rules-based classification fallback.")
    cleaned = request.complaint.lower()

    # 1. Score each category
    scores: Dict[str, int] = {}
    for category, kw_list in KEYWORDS.items():
        scores[category] = _score_keywords(cleaned, kw_list)

    # Find highest scoring category
    best_category = "other"
    max_score = 0
    for category, score in scores.items():
        if score > max_score:
            max_score = score
            best_category = category

    # Refine: forgot PIN vs phishing
    if best_category == "phishing_or_social_engineering":
        if any(_matches_keyword(cleaned, kw) for kw in RESET_PIN_KEYWORDS):
            best_category = "other"

    # 2. Route and set severity
    severity = "low"
    department = "customer_support"
    human_review_required = False
    confidence = max(0.50, min(0.55 + 0.08 * max_score, 0.95))

    if best_category == "wrong_transfer":
        severity = "high"
        department = "dispute_resolution"
    elif best_category == "payment_failed":
        severity = "high"
        department = "payments_ops"
    elif best_category == "duplicate_payment":
        severity = "high"
        department = "payments_ops"
    elif best_category == "merchant_settlement_delay":
        severity = "medium"
        department = "merchant_operations"
    elif best_category == "agent_cash_in_issue":
        severity = "medium"
        department = "agent_operations"
    elif best_category == "phishing_or_social_engineering":
        severity = "critical"
        department = "fraud_risk"
        human_review_required = True
    elif best_category == "refund_request":
        is_contested = any(_matches_keyword(cleaned, kw) for kw in CONTESTED_KEYWORDS)
        if is_contested:
            severity = "high"
            department = "dispute_resolution"
        else:
            severity = "low"
            department = "customer_support"

    # 3. Transaction evidence matching
    complaint_amount = extract_amount(request.complaint)
    complaint_counterparty = extract_counterparty(request.complaint)
    relevant_transaction_id, evidence_verdict, reason_codes = _match_transaction(
        request, complaint_amount, complaint_counterparty
    )

    # 4. Generate response text from safe templates
    agent_summary = AGENT_SUMMARIES.get(best_category, AGENT_SUMMARIES["other"])
    recommended_next_action = RECOMMENDED_ACTIONS.get(best_category, RECOMMENDED_ACTIONS["other"])
    customer_reply = CUSTOMER_REPLIES.get(best_category, CUSTOMER_REPLIES["other"])

    # Enrich summary with amount if extracted
    if complaint_amount > 0.0 and best_category in ("wrong_transfer", "payment_failed", "duplicate_payment"):
        amount_str = f"{complaint_amount:,.2f}" if complaint_amount != int(complaint_amount) else f"{int(complaint_amount):,}"
        agent_summary = agent_summary.rstrip(".") + f" involving {amount_str} BDT."

    return {
        "relevant_transaction_id": relevant_transaction_id,
        "evidence_verdict": evidence_verdict,
        "case_type": best_category,
        "severity": severity,
        "department": department,
        "agent_summary": agent_summary,
        "recommended_next_action": recommended_next_action,
        "customer_reply": customer_reply,
        "human_review_required": human_review_required,
        "confidence": confidence,
        "reason_codes": reason_codes,
    }


# ─── LLM Client Calls ───

async def call_openai(api_key: str, complaint: str, history_json: str) -> Optional[Dict[str, Any]]:
    url = "https://api.openai.com/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Complaint: {complaint}\nTransaction History: {history_json}"},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0.1,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(url, headers=headers, json=payload)
            if response.status_code == 200:
                data = response.json()
                text = data["choices"][0]["message"]["content"]
                return json.loads(text)
            else:
                logger.error(f"OpenAI API error: {response.status_code} - {response.text}")
    except Exception as e:
        logger.exception(f"OpenAI call exception: {e}")
    return None


async def call_anthropic(api_key: str, complaint: str, history_json: str) -> Optional[Dict[str, Any]]:
    url = "https://api.anthropic.com/v1/messages"
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": "claude-3-5-haiku-20241022",
        "max_tokens": 1024,
        "system": SYSTEM_PROMPT,
        "messages": [
            {"role": "user", "content": f"Complaint: {complaint}\nTransaction History: {history_json}"},
        ],
        "temperature": 0.1,
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(url, headers=headers, json=payload)
            if response.status_code == 200:
                data = response.json()
                text = data["content"][0]["text"]
                # Parse JSON block from model output
                match = re.search(r"\{.*\}", text, re.DOTALL)
                if match:
                    return json.loads(match.group(0))
                return json.loads(text)
            else:
                logger.error(f"Anthropic API error: {response.status_code} - {response.text}")
    except Exception as e:
        logger.exception(f"Anthropic call exception: {e}")
    return None


async def analyze_ticket_with_ai(request: TicketRequest) -> Dict[str, Any]:
    """
    Orchestrates LLM calls with a strict 8-second timeout per provider.
    Falls back to the local deterministic rules engine if both LLMs fail.
    """
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()

    # Serialize transaction history for prompt
    history_list = [tx.model_dump() for tx in request.transaction_history]
    history_json = json.dumps(history_list)

    result = None

    # Try OpenAI first
    if openai_key:
        logger.info("Attempting classification via OpenAI...")
        result = await call_openai(openai_key, request.complaint, history_json)

    # Fallback to Anthropic if OpenAI was not configured or failed
    if not result and anthropic_key:
        logger.info("Attempting classification via Anthropic...")
        result = await call_anthropic(anthropic_key, request.complaint, history_json)

    # If both failed or not configured, fallback to rules engine
    if not result:
        result = classify_with_rules(request)

    return result
