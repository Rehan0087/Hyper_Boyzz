# QueueStorm Investigator 🕵️‍♂️

An automated support ticket classification, evidence-matching, and routing web service built using FastAPI, Pydantic, and OpenAI/Anthropic LLMs with robust deterministic fallbacks and safety guardrails.

---

## 🎯 Architecture & Features

1. **Structured Ingestion & Validation**:
   - Built on FastAPI with strict validation utilizing Pydantic models for transactions, request inputs, and response outputs.
   - Customized error handlers to intercept validation errors and return `400 Bad Request` instead of the standard `422 Unprocessable Entity`.
2. **Dual-Layer Analytics**:
   - **LLM Engine**: Leverages OpenAI's `gpt-4o-mini` or Anthropic's `claude-haiku-5-5` to analyze complex multilingual customer complaints (English, Bangla, or mixed Banglish) and map them against transaction histories.
   - **Deterministic Fallback**: Runs a local pattern-matching and regex extraction engine if LLM API keys are missing, rate-limited, or if the API call experiences a latency timeout (>8s).
3. **Empty History Optimization (Short-Circuit)**:
   - Immediately detects empty `transaction_history` arrays, bypassing LLM transaction matching to set `relevant_transaction_id` to `null` and `evidence_verdict` to `insufficient_data` deterministically.
4. **Hardcoded Safety Interceptors**:
   - **Credential Request Shield**: Intercepts `customer_reply` and replaces it with `"Please do not share your PIN or OTP with anyone."` if "PIN", "OTP", or "password" is found.
   - **Refund Promise Rewrite**: Rewrites specific promises like "will refund" or "will reverse" to: `"Any eligible amount will be returned through official channels."`
   - **Suspicious Routing Check**: Triggers when prompt injection attempts or third-party redirection instructions (like WhatsApp or Telegram) are detected, routing the ticket directly to `fraud_risk` and setting `human_review_required` to `true`.

---

## ⚙️ API Endpoints

### 1. Health Check
* **Method**: `GET`
* **Path**: `/health`
* **Response**: `{"status": "ok"}`

### 2. Analyze Ticket
* **Method**: `POST`
* **Path**: `/analyze-ticket`
* **Request Body**:
```json
{
  "ticket_id": "T-101",
  "complaint": "I sent 5000 BDT to 01712345678 by mistake, please return.",
  "language": "en",
  "channel": "app",
  "user_type": "retail",
  "transaction_history": [
    {
      "transaction_id": "TXN_998",
      "timestamp": "2026-06-26T12:00:00",
      "type": "transfer",
      "amount": 5000.0,
      "counterparty": "01712345678",
      "status": "completed"
    }
  ]
}
```
* **Response Body**:
```json
{
  "ticket_id": "T-101",
  "relevant_transaction_id": "TXN_998",
  "evidence_verdict": "consistent",
  "case_type": "wrong_transfer",
  "severity": "high",
  "department": "dispute_resolution",
  "agent_summary": "Customer mistakenly sent 5000 BDT to an incorrect recipient and requests recovery.",
  "recommended_next_action": "Verify recipient account statement and freeze dispute amount.",
  "customer_reply": "We have received your wrong transfer complaint. Our dispute resolution team will investigate this.",
  "human_review_required": false,
  "confidence": 0.95,
  "reason_codes": []
}
```

---

## 🚀 Local Runbook & Setup

### Requirements
* Python 3.10+
* Virtual Environment setup (`venv`)

### 1. Environment Configuration
Clone the repo, copy the environment template and edit `.env`:
```bash
cp .env.example .env
```
Fill in the API keys:
- `OPENAI_API_KEY`: API key for GPT-4o-mini.
- `ANTHROPIC_API_KEY`: API key for Claude Haiku 5.5 (model can be changed with `ANTHROPIC_MODEL`).
*(If both keys are omitted, the application runs automatically on the local rules engine.)*

### 2. Install Dependencies
```bash
python -m venv venv
# On Windows:
venv\Scripts\activate
# On Linux/macOS:
source venv/bin/activate

pip install -r requirements.txt
```

### 3. Run the Server
On Windows, you can simply run:
```cmd
.\run.bat
```
On Linux/macOS:
```bash
./run.sh
```
*(This script will automatically verify/install requirements, open `http://127.0.0.1:8000/` in your default browser, and boot up the Uvicorn server.)*

For manual start:
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. Run the Test Suite
On Windows, you can run:
```cmd
.\test.bat
```
On Linux/macOS:
```bash
./test.sh
```
*(This script runs the complete validation suite and prints formatted results.)*

For manual test execution:
```bash
pytest -v
```

---

## 🐳 Docker Deployment

To build and run the lightweight containerized service:

```bash
# Build the production Docker image
docker build -t queuestorm-investigator .

# Run the container exposing port 8000
docker run -d -p 8000:8000 --env-file .env --name investigator queuestorm-investigator

# Verify container is running and healthy
curl http://localhost:8000/health
# → {"status": "ok"}
```

---

## 🧠 Submission Information & Explanations

### 1. AI/Model Usage (Hybrid System)
QueueStorm Investigator utilizes a **hybrid AI and rule-based system** designed for high reliability, speed, and safety:
* **Primary LLMs**: If API keys are set in `.env`, the system attempts classification and reasoning using OpenAI's `gpt-4o-mini` or Anthropic's `claude-haiku-5-5` with a strict **8-second timeout** to stay well within the judge's request limits.
* **Deterministic Fallback**: If LLM API keys are missing, rate-limited, or if the API call times out, the service automatically falls back to a locally executed rules engine. This engine uses bilingual pattern-matching (supporting English, Bangla, and Banglish) and regex-based extraction of transaction numbers and monetary amounts.

### 2. Safety Logic (OTP/PIN/Refund/Reversal Safeguards)
The system incorporates hardcoded interceptors in [safety_filters.py](app/safety_filters.py) that run after the classifier outputs to guarantee safety compliance:
* **Credential Shield**: Replaces the customer reply with `"Please do not share your PIN or OTP with anyone."` if any key credential word (PIN, OTP, password, CVV) is requested or detected.
* **Refund Guarantee Safeguard**: Any text promising direct refunds or reversals (e.g., "we will refund", "has been reversed") is rewritten to the compliant phrase: `"Any eligible amount will be returned through official channels."`
* **Suspicious Routing Check**: If a prompt injection attempt is detected in the input complaint, or if the LLM output suggests third-party routing (e.g. WhatsApp, Telegram, external URLs), the ticket is immediately routed to the `fraud_risk` department with `human_review_required` set to `true`.

### 3. LLM Output Validation
Every LLM answer is checked before use: enum fields must hold allowed values, the text fields must be non-empty, and `relevant_transaction_id` must exist in the submitted history. Confidence is clamped to 0–1. An answer that fails these checks is discarded and the next provider (or the local rules engine) is used, so a malformed LLM reply never causes a 500.

### 4. Known Limitations
* **Bilingual Nuances**: The local keyword matching fallback relies on specific word-boundary-aware dictionaries. While highly accurate, highly complex sentence structures or typos in critical words might lead the rules engine to classify a ticket as `other`.
* **Out-of-History Events**: If a customer files a complaint about a transaction that occurred outside of the provided `transaction_history` array, the system correctly labels the verdict as `insufficient_data`.
* **API Latency**: Under extreme network latency, API calls might default to the local fallback rules engine. This ensures the service remains responsive under the strict timeout threshold.

### 5. MODELS (Required Deliverable)
This project is configured to run in a hybrid/fallback configuration supporting the following model options:
* **GPT-4o-Mini** (via OpenAI API)
  - *Where it runs*: External OpenAI cloud API.
  - *Why it was chosen*: Best-in-class multi-lingual extraction accuracy, native JSON Schema formatting, and latency profiles well under the timeout envelope.
* **Claude Haiku 5.5** (via Anthropic API)
  - *Where it runs*: External Anthropic cloud API.
  - *Why it was chosen*: Strong reasoning on transaction history logs, high reliability, and excellent fallback execution.
* **Local Deterministic Classifier** (Bilingual Regex & scoring engine)
  - *Where it runs*: Locally in the service process/Docker container (no network request required).
  - *Why it was chosen*: Ensures 100% uptime, zero cost, and instant execution. Designed with bilingual keyword scoring and custom rules matching to ensure full compliance with the problem statement rubric when external LLM credentials are unconfigured or fail.

