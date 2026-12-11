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
        "deducted twice", "cut twice", "two payment", "twice",
        # Bangla
        "দুইবার", "দুবার কেটেছে", "ডাবল পেমেন্ট", "দুইবার কাটছে", "দুবার", "ডবল",
        # Banglish
        "duibar", "double cut", "2 bar keteche",
    ],
    "merchant_settlement_delay": [
        # English
        "settlement delay", "merchant not paid", "merchant payment pending",
        "merchant hasn't received", "settlement pending", "merchant settlement",
        "shop didn't get money", "store payment delayed", "sales",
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
        "এজেন্ট ক্যাশ ইন", "ক্যাশ ইন হয়নি", "এজেন্ট সমস্যা", "এজেন্টের",
        # Banglish
        "agent cashin", "cash in hoyni", "agent problem",
    ],
    "refund_request": [
        # English
        "refund", "chargeback", "return money", "reverse transaction",
        "cancel order", "cancel transaction", "give back money", "money back",
        "changed my mind", "don't want it",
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
    Check if a keyword exists in the cleaned text with word boundaries.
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


def _determine_case_type_pre_match(complaint: str) -> str:
    cleaned = complaint.lower()
    
    # Check simple score dictionary
    scores = {}
    for category, kw_list in KEYWORDS.items():
        scores[category] = _score_keywords(cleaned, kw_list)
        
    # Phishing overrides PIN reset
    is_phish_term = any(_matches_keyword(cleaned, kw) for kw in KEYWORDS["phishing_or_social_engineering"])
    is_reset_term = any(_matches_keyword(cleaned, kw) for kw in RESET_PIN_KEYWORDS)
    if is_phish_term and not is_reset_term:
        scores["phishing_or_social_engineering"] = scores.get("phishing_or_social_engineering", 0) + 10

    # Agent cash-in checks
    has_cash_in = any(k in cleaned for k in ["cash in", "cashin", "ক্যাশ ইন", "ক্যাশইন"])
    has_agent = any(k in cleaned for k in ["agent", "এজেন্ট", "এজেন্টের"])
    if has_cash_in and has_agent:
        scores["agent_cash_in_issue"] = scores.get("agent_cash_in_issue", 0) + 10

    # Wrong transfer P2P bonus
    if any(k in cleaned for k in ["brother", "sister", "friend", "he says", "she says"]):
        scores["wrong_transfer"] = scores.get("wrong_transfer", 0) + 15

    best_category = "other"
    max_score = 0
    for category, score in scores.items():
        if score > max_score:
            max_score = score
            best_category = category
            
    # Downgrade to other if it is a PIN reset query
    if best_category == "phishing_or_social_engineering" and is_reset_term:
        best_category = "other"
            
    return best_category


def _match_transaction(
    request: TicketRequest,
    complaint_amount: float,
    complaint_counterparty: Optional[str],
) -> tuple:
    """
    Matches complaint details against transaction history.
    Returns (relevant_transaction_id, evidence_verdict, reason_codes).
    """
    history = request.transaction_history or []
    if not history:
        return None, "insufficient_data", ["empty_history"]

    # Extract explicit transaction IDs from complaint text
    explicit_tx_id = None
    tx_match = re.search(r'\b(TXN[-_]?\d+)\b', request.complaint, re.IGNORECASE)
    if tx_match:
        explicit_tx_id = tx_match.group(1).upper().replace("_", "-")

    # If explicit transaction ID is provided, look for it in history
    if explicit_tx_id:
        for tx in history:
            if tx.transaction_id.upper().replace("_", "-") == explicit_tx_id:
                case_type = _determine_case_type_pre_match(request.complaint)
                if case_type == "wrong_transfer":
                    other_txs = [t for t in history if t.transaction_id != tx.transaction_id]
                    completed_transfers_to_recipient = [
                        t for t in other_txs
                        if t.counterparty == tx.counterparty and t.status == "completed" and t.type in ("transfer", "payment")
                    ]
                    if len(completed_transfers_to_recipient) >= 2:
                        return tx.transaction_id, "inconsistent", ["wrong_transfer_claim", "established_recipient_pattern", "evidence_inconsistent"]
                    return tx.transaction_id, "consistent", []
                
                reason_codes = []
                if complaint_amount > 0.0 and abs(tx.amount - complaint_amount) >= 0.01:
                    reason_codes.append("amount_mismatch")
                if complaint_counterparty and complaint_counterparty not in tx.counterparty:
                    reason_codes.append("counterparty_mismatch")
                
                if not reason_codes:
                    return tx.transaction_id, "consistent", []
                else:
                    return tx.transaction_id, "inconsistent", reason_codes

    # If complaint is vague
    if complaint_amount == 0.0 and not complaint_counterparty:
        return None, "insufficient_data", ["vague_complaint", "needs_clarification"]

    # Filter transactions that match the amount
    matching_amount_txs = []
    if complaint_amount > 0.0:
        matching_amount_txs = [tx for tx in history if abs(tx.amount - complaint_amount) < 0.01]
    else:
        matching_amount_txs = list(history)

    if not matching_amount_txs:
        # Return the most recent but mark it inconsistent
        sorted_history = sorted(history, key=lambda x: x.timestamp, reverse=True)
        return sorted_history[0].transaction_id, "inconsistent", ["amount_mismatch"]

    # Handle multiple matches
    if len(matching_amount_txs) > 1:
        if complaint_counterparty:
            filtered = [tx for tx in matching_amount_txs if complaint_counterparty in tx.counterparty]
            if len(filtered) == 1:
                matching_amount_txs = filtered
            elif len(filtered) > 1:
                matching_amount_txs = filtered
        
        if len(matching_amount_txs) > 1:
            case_type = _determine_case_type_pre_match(request.complaint)
            if case_type == "duplicate_payment":
                sorted_by_time = sorted(matching_amount_txs, key=lambda x: x.timestamp)
                return sorted_by_time[-1].transaction_id, "consistent", []
            else:
                return None, "insufficient_data", ["ambiguous_match", "needs_clarification"]

    # Exactly 1 transaction matches the amount
    tx = matching_amount_txs[0]

    case_type = _determine_case_type_pre_match(request.complaint)
    if case_type == "wrong_transfer":
        other_txs = [t for t in history if t.transaction_id != tx.transaction_id]
        completed_transfers_to_recipient = [
            t for t in other_txs
            if t.counterparty == tx.counterparty and t.status == "completed" and t.type in ("transfer", "payment")
        ]
        if len(completed_transfers_to_recipient) >= 2:
            return tx.transaction_id, "inconsistent", ["wrong_transfer_claim", "established_recipient_pattern", "evidence_inconsistent"]
        
        return tx.transaction_id, "consistent", []

    reason_codes = []
    if complaint_counterparty and complaint_counterparty not in tx.counterparty:
        reason_codes.append("counterparty_mismatch")

    if not reason_codes:
        return tx.transaction_id, "consistent", []
    else:
        return tx.transaction_id, "inconsistent", reason_codes


def classify_with_rules(request: TicketRequest) -> Dict[str, Any]:
    """
    Local deterministic fallback engine when LLM is unavailable or times out.
    Uses bilingual keyword scoring to classify and match evidence.
    """
    logger.info("Executing rules-based classification fallback.")
    cleaned = request.complaint.lower()

    # Determine case type
    best_category = _determine_case_type_pre_match(request.complaint)

    # Route and set severity
    severity = "low"
    department = "customer_support"
    confidence = 0.90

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
    elif best_category == "refund_request":
        is_contested = any(_matches_keyword(cleaned, kw) for kw in CONTESTED_KEYWORDS)
        if is_contested:
            severity = "high"
            department = "dispute_resolution"
        else:
            severity = "low"
            department = "customer_support"

    # Transaction evidence matching
    complaint_amount = extract_amount(request.complaint)
    complaint_counterparty = extract_counterparty(request.complaint)
    relevant_transaction_id, evidence_verdict, reason_codes = _match_transaction(
        request, complaint_amount, complaint_counterparty
    )

    # Adjust severity for pending agent cash in issues to high
    if best_category == "agent_cash_in_issue" and evidence_verdict == "consistent":
        tx_obj = next((t for t in request.transaction_history if t.transaction_id == relevant_transaction_id), None)
        if tx_obj and tx_obj.status == "pending":
            severity = "high"

    # Adjust wrong_transfer severity if not consistent
    if best_category == "wrong_transfer" and evidence_verdict != "consistent":
        severity = "medium"

    # Route Human Review Required
    human_review_required = False
    if best_category == "phishing_or_social_engineering":
        human_review_required = True
    elif best_category == "wrong_transfer":
        human_review_required = (relevant_transaction_id is not None)
    elif best_category == "agent_cash_in_issue":
        human_review_required = (relevant_transaction_id is not None)
    elif best_category == "duplicate_payment":
        human_review_required = (relevant_transaction_id is not None)

    # Dynamic Agent Summary: every fact below comes from the request itself.
    tx_id_str = relevant_transaction_id or ""
    amount_val = complaint_amount
    tx_obj = next(
        (t for t in (request.transaction_history or []) if t.transaction_id == relevant_transaction_id),
        None,
    )

    def _fmt_amount(value) -> str:
        if not value:
            return "an unspecified amount"
        return f"{int(value)} BDT" if float(value).is_integer() else f"{value:.2f} BDT"

    amount_str = _fmt_amount(tx_obj.amount if tx_obj else amount_val)
    if tx_obj:
        tx_ref = f"{tx_obj.transaction_id} ({tx_obj.type}, {amount_str} to {tx_obj.counterparty}, status {tx_obj.status})"
    else:
        tx_ref = "no matching transaction in the provided history"

    if best_category == "wrong_transfer":
        if evidence_verdict == "consistent":
            agent_summary = f"Customer reports a wrong transfer of {amount_str}. Matching transaction: {tx_ref}."
        elif evidence_verdict == "inconsistent":
            prior = sum(
                1 for t in (request.transaction_history or [])
                if tx_obj and t.counterparty == tx_obj.counterparty and t.transaction_id != tx_obj.transaction_id
            )
            pattern = (
                f" History shows {prior} other transaction(s) with the same counterparty, suggesting an established recipient."
                if prior else " The transaction details do not fully match the complaint."
            )
            agent_summary = f"Customer claims a wrong transfer of {amount_str}. Closest transaction: {tx_ref}.{pattern}"
        else:
            same_amount = [
                t for t in (request.transaction_history or [])
                if amount_val and abs(t.amount - amount_val) < 0.01
            ]
            if len(same_amount) > 1:
                agent_summary = (
                    f"Customer reports a transfer of {amount_str} that went wrong. "
                    f"{len(same_amount)} transactions of that amount exist, so the intended one cannot be identified without more input."
                )
            else:
                agent_summary = f"Customer reports a wrong transfer of {amount_str}, but no transaction in the history clearly matches."

    elif best_category == "payment_failed":
        agent_summary = f"Customer reports a failed payment of {amount_str} with balance possibly deducted. Related transaction: {tx_ref}."

    elif best_category == "refund_request":
        agent_summary = f"Customer requests a refund of {amount_str}. Related transaction: {tx_ref}."

    elif best_category == "phishing_or_social_engineering":
        agent_summary = "Customer reports a possible phishing or social-engineering attempt involving requests for account credentials. Likely fraud attempt; needs fraud team review."

    elif best_category == "agent_cash_in_issue":
        agent_summary = f"Customer reports a cash-in of {amount_str} through an agent not reflected in balance. Related transaction: {tx_ref}."

    elif best_category == "merchant_settlement_delay":
        agent_summary = f"Merchant reports a delayed settlement of {amount_str}. Related transaction: {tx_ref}."

    elif best_category == "duplicate_payment":
        dupes = [
            t.transaction_id for t in (request.transaction_history or [])
            if tx_obj and t.counterparty == tx_obj.counterparty and abs(t.amount - tx_obj.amount) < 0.01
        ]
        dupe_str = f" Identical payments found: {', '.join(dupes)}." if len(dupes) > 1 else ""
        agent_summary = f"Customer reports a duplicate payment of {amount_str}. Suspected duplicate: {tx_ref}.{dupe_str}"

    else:
        if evidence_verdict == "insufficient_data" and not relevant_transaction_id:
            agent_summary = "Customer reports a concern without enough detail (transaction, amount, or issue) to identify a relevant transaction."
        else:
            agent_summary = f"Customer reports a general account issue requiring support attention. Related transaction: {tx_ref}."

    # Dynamic Next Action
    if best_category == "wrong_transfer":
        if evidence_verdict == "consistent":
            recommended_next_action = f"Verify {tx_id_str} details with the customer and initiate the wrong-transfer dispute workflow per policy."
        elif evidence_verdict == "inconsistent":
            recommended_next_action = "Flag for human review. Verify with the customer whether this was genuinely a wrong transfer given the established transaction pattern with this recipient."
        else:
            recipient_ref = "brother's" if "brother" in cleaned else "recipient's"
            recommended_next_action = f"Reply to customer asking for the {recipient_ref} number to identify the correct transaction. Do not initiate dispute until the transaction is confirmed."
            
    elif best_category == "payment_failed":
        recommended_next_action = f"Investigate {tx_id_str} ledger status. If balance was deducted on a failed payment, initiate the automatic reversal flow within standard SLA."
        
    elif best_category == "refund_request":
        recommended_next_action = "Inform the customer that refund eligibility depends on the merchant's own policy. Provide guidance on contacting the merchant directly for a refund."
        
    elif best_category == "phishing_or_social_engineering":
        recommended_next_action = "Escalate to fraud_risk team immediately. Confirm to customer that the company never asks for OTP. Log the reported number for fraud pattern analysis."
        
    elif best_category == "agent_cash_in_issue":
        recommended_next_action = f"Investigate {tx_id_str} pending status with agent operations. Confirm settlement state and resolve within the standard cash-in SLA."
        
    elif best_category == "merchant_settlement_delay":
        recommended_next_action = "Route to merchant_operations to verify settlement batch status. If the batch is delayed, communicate a revised ETA to the merchant."
        
    elif best_category == "duplicate_payment":
        recommended_next_action = f"Verify the duplicate with payments_ops. If the biller confirms only one payment was received, initiate reversal of {tx_id_str}."
        
    else:
        recommended_next_action = "Reply to customer asking for specific details: which transaction, what amount, what went wrong, and approximate time."

    # Dynamic Customer Reply
    is_bangla = request.language == "bn" or "bn" in (request.language or "") or any(c in cleaned for c in "অআইঈউঊঋএঐওঔকখগঘঙচছজঝঞটঠডঢণতথদধনপফবভমযরলশষসহড়ঢ়য়")
    if is_bangla:
        if best_category == "agent_cash_in_issue":
            customer_reply = f"আপনার লেনদেন {tx_id_str} এর বিষয়ে আমরা অবগত হয়েছি। আমাদের এজেন্ট অপারেশন্স দল এটি দ্রুত যাচাই করবে এবং অফিসিয়াল চ্যানেলে আপনাকে জানাবে। অনুগ্রহ করে কারো সাথে আপনার পিন বা ওটিপি শেয়ার করবেন না।"
        elif best_category == "phishing_or_social_engineering":
            customer_reply = "সতর্ক থাকার জন্য ধন্যবাদ। আমরা কখনো আপনার পিন বা ওটিপি চাই না। অনুগ্রহ করে কারো সাথে এগুলো শেয়ার করবেন না। আমাদের প্রতারণা রোধ দল বিষয়টি দেখছে।"
        else:
            customer_reply = "আপনার অভিযোগটি আমরা পেয়েছি। অনুগ্রহ করে কারো সাথে আপনার পিন বা ওটিপি শেয়ার করবেন না। আমাদের টিম এটি পর্যালোচনা করে আপনার সাথে যোগাযোগ করবে।"
    else:
        if best_category == "wrong_transfer":
            if evidence_verdict == "consistent":
                customer_reply = f"We have noted your concern about transaction {tx_id_str}. Please do not share your PIN or OTP with anyone. Our dispute team will review the case and contact you through official support channels."
            elif evidence_verdict == "inconsistent":
                customer_reply = f"We have received your request regarding transaction {tx_id_str}. Please do not share your PIN or OTP with anyone. Our dispute team will review the case carefully and contact you through official support channels."
            else:
                recipient_ref = "brother's" if "brother" in cleaned else "recipient's"
                customer_reply = f"Thank you for reaching out. We see multiple transactions of {int(amount_val)} BDT on that date. Could you share your {recipient_ref} number so we can identify the right transaction? Please do not share your PIN or OTP with anyone."
                
        elif best_category == "payment_failed":
            customer_reply = f"We have noted that transaction {tx_id_str} may have caused an unexpected balance deduction. Our payments team will review the case and any eligible amount will be returned through official channels. Please do not share your PIN or OTP with anyone."
            
        elif best_category == "refund_request":
            customer_reply = "Thank you for reaching out. Refunds for completed merchant payments depend on the merchant's own policy. We recommend contacting the merchant directly. If you need help reaching them, please reply and we will guide you. Please do not share your PIN or OTP with anyone."
            
        elif best_category == "phishing_or_social_engineering":
            customer_reply = "Thank you for reaching out before sharing any information. We never ask for your PIN, OTP, or password under any circumstances. Please do not share these with anyone, even if they claim to be from us. Our fraud team has been notified of this incident."
            
        elif best_category == "merchant_settlement_delay":
            customer_reply = f"We have noted your concern about settlement {tx_id_str}. Our merchant operations team will check the batch status and update you on the expected settlement time through official channels."
            
        elif best_category == "duplicate_payment":
            customer_reply = f"We have noted the possible duplicate payment for transaction {tx_id_str}. Our payments team will verify with the biller and any eligible amount will be returned through official channels. Please do not share your PIN or OTP with anyone."
            
        else:
            customer_reply = "Thank you for reaching out. To help you faster, please share the transaction ID, the amount involved, and a short description of what went wrong. Please do not share your PIN or OTP with anyone."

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
        "model": os.getenv("ANTHROPIC_MODEL", "claude-haiku-5-5"),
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
                match = re.search(r"\{.*\}", text, re.DOTALL)
                if match:
                    return json.loads(match.group(0))
                return json.loads(text)
            else:
                logger.error(f"Anthropic API error: {response.status_code} - {response.text}")
    except Exception as e:
        logger.exception(f"Anthropic call exception: {e}")
    return None


_ALLOWED_VALUES = {
    "evidence_verdict": {"consistent", "inconsistent", "insufficient_data"},
    "case_type": {
        "wrong_transfer", "payment_failed", "refund_request", "duplicate_payment",
        "merchant_settlement_delay", "agent_cash_in_issue",
        "phishing_or_social_engineering", "other",
    },
    "severity": {"low", "medium", "high", "critical"},
    "department": {
        "customer_support", "dispute_resolution", "payments_ops",
        "merchant_operations", "agent_operations", "fraud_risk",
    },
}


def validate_llm_result(result: Any, request: TicketRequest) -> Optional[Dict[str, Any]]:
    """
    Checks an LLM answer against the response contract.
    Returns a cleaned dict, or None when the answer cannot be trusted
    (so the caller falls back to the rules engine instead of returning a 500).
    """
    if not isinstance(result, dict):
        return None

    for field, allowed in _ALLOWED_VALUES.items():
        if result.get(field) not in allowed:
            logger.warning(f"LLM returned invalid {field}={result.get(field)!r}; discarding LLM answer")
            return None

    for field in ("agent_summary", "recommended_next_action", "customer_reply"):
        if not isinstance(result.get(field), str) or not result[field].strip():
            logger.warning(f"LLM returned empty or non-string {field}; discarding LLM answer")
            return None

    # The transaction id must be one that actually exists in the history.
    known_ids = {tx.transaction_id for tx in (request.transaction_history or [])}
    txn_id = result.get("relevant_transaction_id")
    if txn_id is not None and txn_id not in known_ids:
        logger.warning(f"LLM referenced unknown transaction {txn_id!r}; discarding LLM answer")
        return None

    if not isinstance(result.get("human_review_required"), bool):
        result["human_review_required"] = str(result.get("human_review_required")).lower() == "true"

    try:
        confidence = float(result.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    result["confidence"] = min(max(confidence, 0.0), 1.0)

    codes = result.get("reason_codes") or []
    result["reason_codes"] = [str(c) for c in codes] if isinstance(codes, list) else []

    return result


async def analyze_ticket_with_ai(request: TicketRequest) -> Dict[str, Any]:
    """
    Orchestrates LLM calls with a strict 8-second timeout per provider.
    Falls back to the local deterministic rules engine if both LLMs fail or are unconfigured.
    """
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()
    anthropic_key = os.getenv("ANTHROPIC_API_KEY", "").strip()

    history_list = [tx.model_dump() for tx in request.transaction_history]
    history_json = json.dumps(history_list)

    result = None

    if openai_key:
        logger.info("Attempting classification via OpenAI...")
        result = validate_llm_result(
            await call_openai(openai_key, request.complaint, history_json), request
        )

    if not result and anthropic_key:
        logger.info("Attempting classification via Anthropic...")
        result = validate_llm_result(
            await call_anthropic(anthropic_key, request.complaint, history_json), request
        )

    if not result:
        result = classify_with_rules(request)

    return result
