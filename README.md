# QueueStorm Investigator 🕵️‍♂️

An automated support ticket classification, evidence-matching, and routing web service built using FastAPI, Pydantic, and OpenAI/Anthropic LLMs with robust deterministic fallbacks and safety guardrails.

---

## 🎯 Architecture & Features

1. **Structured Ingestion & Validation**:
   - Built on FastAPI with strict validation utilizing Pydantic models for transactions, request inputs, and response outputs.
   - Customized error handlers to intercept validation errors and return `400 Bad Request` instead of the standard `422 Unprocessable Entity`.
2. **Dual-Layer Analytics**:
   - **LLM Engine**: Leverages OpenAI's `gpt-4o-mini` or Anthropic's `claude-3.5-haiku` to analyze complex multilingual customer complaints (English, Bangla, or mixed Banglish) and map them against transaction histories.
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
- `ANTHROPIC_API_KEY`: API key for Claude 3.5 Haiku.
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
```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. Run the Test Suite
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
