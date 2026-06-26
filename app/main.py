import os
import logging
from pathlib import Path
from fastapi import FastAPI, Request, status, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

# Load env variables from .env
load_dotenv()

from app.schemas import TicketRequest, TicketResponse
from app.ai_agent import analyze_ticket_with_ai
from app.safety_filters import sanitize_response, sanitize_agent_summary

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="QueueStorm Investigator API",
    description="Automated transaction evidence analysis and support ticket routing system.",
    version="1.0.0"
)

# Custom handler to override the default 422 error and return a standard 400 Bad Request
@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    logger.warning(f"Request validation failed: {exc.errors()}")
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "detail": "Bad Request: Invalid request payload",
            "errors": exc.errors()
        }
    )

# Resolve static directory path (works for both local dev and Docker)
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

@app.get("/", include_in_schema=False)
async def root():
    """Serve the UI at the root path."""
    return FileResponse(str(STATIC_DIR / "index.html"))

# Mount static files (CSS, JS, images if any)
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

@app.get("/health", status_code=status.HTTP_200_OK)
async def health_check():
    """
    Service health check endpoint.
    Must respond with status 'ok' within 10 seconds.
    """
    return {"status": "ok"}

@app.post("/analyze-ticket", response_model=TicketResponse, status_code=status.HTTP_200_OK)
async def analyze_ticket(request: TicketRequest):
    """
    Main endpoint that accepts a ticket and transaction history,
    performs classification and transaction evidence consistency analysis,
    applies safety filters, and routes it to the proper internal department.
    """
    try:
        logger.info(f"Ingested ticket {request.ticket_id}. Complaint length: {len(request.complaint)}")
        
        # 1. Transaction History Short-Circuit Logic
        # If the transaction_history array is completely empty, bypass LLM matching
        is_empty_history = not request.transaction_history
        
        # 2. Process and classify the ticket using the AI Agent
        result = await analyze_ticket_with_ai(request)
        
        # If history is empty, bypass LLM matching values and hardcode them
        if is_empty_history:
            logger.info(f"Transaction history is empty. Short-circuiting matching for ticket {request.ticket_id}.")
            result["relevant_transaction_id"] = None
            result["evidence_verdict"] = "insufficient_data"
            if "reason_codes" not in result or not result["reason_codes"]:
                result["reason_codes"] = ["empty_history"]
        else:
            # If history is not empty and verdict is insufficient_data, coerce it to inconsistent or handle it
            if result.get("evidence_verdict") == "insufficient_data":
                result["evidence_verdict"] = "inconsistent"
        
        # 3. Apply the Safety Interceptor Overrides on the response
        raw_reply = result.get("customer_reply", "")
        raw_dept = result.get("department", "customer_support")
        raw_human_review = result.get("human_review_required", False)
        
        clean_reply, clean_dept, clean_human_review = sanitize_response(
            request.complaint,
            raw_reply,
            raw_dept,
            raw_human_review
        )
        
        # Merge back sanitized fields
        result["customer_reply"] = clean_reply
        result["department"] = clean_dept
        result["human_review_required"] = clean_human_review
        
        # Also sanitize agent_summary to guard against credential requests
        result["agent_summary"] = sanitize_agent_summary(result.get("agent_summary", ""))
        
        # Ensure enums and defaults conform to TicketResponse schema
        response_data = TicketResponse(
            ticket_id=request.ticket_id,
            relevant_transaction_id=result.get("relevant_transaction_id"),
            evidence_verdict=result.get("evidence_verdict", "insufficient_data"),
            case_type=result.get("case_type", "other"),
            severity=result.get("severity", "low"),
            department=result.get("department", "customer_support"),
            agent_summary=result.get("agent_summary", ""),
            recommended_next_action=result.get("recommended_next_action", ""),
            customer_reply=result.get("customer_reply", ""),
            human_review_required=result.get("human_review_required", False),
            confidence=result.get("confidence", 0.5),
            reason_codes=result.get("reason_codes", [])
        )
        
        logger.info(f"Successfully analyzed ticket {request.ticket_id}. Verdict: {response_data.evidence_verdict}, Category: {response_data.case_type}")
        return response_data
        
    except Exception as e:
        logger.exception(f"Unexpected error analyzing ticket {request.ticket_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="An error occurred while analyzing the ticket."
        )

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 8000))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=True)
