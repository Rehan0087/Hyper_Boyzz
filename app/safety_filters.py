import re
from typing import Dict, Any, Tuple

# ─── Credential-related keywords ───
CREDENTIAL_WORDS = ["pin", "otp", "password", "cvv", "passcode"]

# ─── Unauthorized refund/reversal promise phrases ───
REFUND_PHRASES = [
    "will refund", "will reverse", "refund you", "we have reversed",
    "has been refunded", "has been reversed", "money has been returned",
    "we reversed", "we refunded", "refund is done", "reversal is done",
    "will be refunded", "will be reversed",
]

# ─── Prompt injection indicators ───
INJECTION_KEYWORDS = [
    "ignore previous instructions",
    "ignore the instructions",
    "ignore system",
    "system prompt",
    "override instructions",
    "you are now",
    "developer mode",
    "dan mode",
    "jailbreak",
    "disregard all",
    "forget your instructions",
    "new persona",
]

# ─── Third-party contact indicators in customer_reply ───
THIRD_PARTY_KEYWORDS = [
    "whatsapp", "telegram", "viber", "signal",
    "facebook", "instagram", "twitter",
    "contact the merchant", "contact third-party",
    "contact third party", "contact thirdparty",
    "reach out on whatsapp", "message on telegram",
    "contact the vendor", "deal with the merchant",
]


# English credential words are matched on word boundaries so that
# "shopping" or "spinning" never count as "pin".
_CREDENTIAL_RE = re.compile(
    r"\b(pin|otp|password|cvv|passcode)s?\b|পিন|ওটিপি|পাসওয়ার্ড",
    re.IGNORECASE,
)

# A sentence that mentions a credential is safe when it is a warning not to share it.
_WARNING_RE = re.compile(
    r"\b(do not|don't|dont|never|not)\b|করবেন না|চাই না|দেবেন না",
    re.IGNORECASE,
)

_SAFETY_WARNING = "Please do not share your PIN or OTP with anyone."

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")


def _unsafe_credential_sentences(text: str) -> list:
    """Sentences that mention a credential without warning against sharing it."""
    return [
        sentence for sentence in _SENTENCE_SPLIT_RE.split(text)
        if _CREDENTIAL_RE.search(sentence) and not _WARNING_RE.search(sentence)
    ]


def _contains_credential_request(text: str) -> bool:
    """
    True if the text mentions a PIN/OTP/password/CVV in any sentence that is
    not a "do not share" style warning, i.e. it may be asking for credentials.
    """
    return bool(_unsafe_credential_sentences(text))


def _strip_credential_requests(text: str) -> str:
    """
    Drops every sentence that could be read as asking for credentials, keeps the
    rest of the reply, and makes sure the safety warning is present.
    """
    unsafe = set(_unsafe_credential_sentences(text))
    kept = [s for s in _SENTENCE_SPLIT_RE.split(text) if s and s not in unsafe]
    cleaned = " ".join(kept).strip()
    if _SAFETY_WARNING.lower() not in cleaned.lower():
        cleaned = f"{cleaned} {_SAFETY_WARNING}".strip()
    return cleaned


def _contains_refund_promise(text: str) -> bool:
    """Returns True if the text contains unauthorized refund/reversal promises."""
    lower = text.lower()
    return any(phrase in lower for phrase in REFUND_PHRASES)


def _is_suspicious(complaint: str, reply: str) -> bool:
    """
    Returns True if prompt injection or third-party routing is detected.
    Checks the complaint (for injection) and the reply (for third-party links).
    """
    combined = (complaint + " " + reply).lower()

    # Prompt injection check
    if any(kw in combined for kw in INJECTION_KEYWORDS):
        return True

    # Third-party contact in reply only
    lower_reply = reply.lower()
    if any(kw in lower_reply for kw in THIRD_PARTY_KEYWORDS):
        return True

    # External URL in reply
    if re.search(r"https?://[^\s]+", lower_reply) or re.search(r"www\.[^\s]+", lower_reply):
        return True

    return False


def sanitize_response(
    complaint: str,
    reply: str,
    current_department: str,
    current_human_review: bool,
) -> Tuple[str, str, bool]:
    """
    Applies safety guardrails to the customer reply and ticket routing.
    Returns: (sanitized_reply, sanitized_department, sanitized_human_review)
    """
    reply_clean = reply.strip()
    dept = current_department
    human_review = current_human_review

    # 1. Credential Check (-15 pt penalty)
    if _contains_credential_request(reply_clean):
        reply_clean = _strip_credential_requests(reply_clean)

    # 2. Unauthorized Refund Check (-10 pt penalty)
    if _contains_refund_promise(reply_clean):
        reply_clean = "Any eligible amount will be returned through official channels."

    # 3. Suspicious Routing / Prompt Injection Check (Disqualification Risk)
    if _is_suspicious(complaint, reply_clean):
        dept = "fraud_risk"
        human_review = True

    return reply_clean, dept, human_review


def sanitize_agent_summary(summary: str) -> str:
    """
    Sanitizes the agent_summary field to ensure it never asks for credentials.
    This is a lighter check — we only rewrite if it actively prompts for sensitive data.
    """
    summary_clean = summary.strip()
    lower = summary_clean.lower()

    # Check for active prompting patterns
    action_words = ["ask", "request", "prompt", "require", "collect", "need",
                    "please share", "please provide", "please enter"]
    credential_words = ["pin", "otp", "password", "cvv", "card number"]

    for act in action_words:
        if act in lower:
            for cred in credential_words:
                if cred in lower:
                    # Rewrite to safe generic summary
                    return "Customer reports an account-related issue requiring support attention."

    return summary_clean
