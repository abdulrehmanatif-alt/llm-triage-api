import json
import os
import random
import time
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from openai import OpenAI

from src.llm.schema import TriageRequest, TriageResponse

load_dotenv()

app = FastAPI()

PROMPT_PATH = Path(__file__).parent / "llm" / "prompt_v1.txt"
REPAIR_PROMPT_PATH = Path(__file__).parent / "llm" / "repair_prompt_v1.txt"
QUARANTINE_DIR = Path(__file__).parent.parent / "quarantine"

PROMPT_VERSION = "v1"
MAX_RETRIES = 3


def build_prompt(text: str) -> str:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    return prompt.replace("{text}", text)


def build_repair_prompt(user_text: str, invalid_response: str) -> str:
    prompt = REPAIR_PROMPT_PATH.read_text(encoding="utf-8")
    return prompt.replace("{user_text}", user_text).replace(
        "{invalid_response}", invalid_response
    )


def parse_and_validate(content: str) -> TriageResponse:
    data = json.loads(content)
    return TriageResponse.model_validate(data)


def quarantine_response(content: str) -> None:
    QUARANTINE_DIR.mkdir(exist_ok=True)

    files = list(QUARANTINE_DIR.glob("failure_*.txt"))
    filename = QUARANTINE_DIR / f"failure_{len(files) + 1}.txt"

    filename.write_text(content, encoding="utf-8")


def log_model_call(
    *,
    model: str,
    input_tokens: int,
    output_tokens: int,
    duration_ms: int,
    repair: bool,
) -> None:
    log_entry = {
        "prompt_version": PROMPT_VERSION,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "duration_ms": duration_ms,
        "repair": repair,
    }

    print(json.dumps(log_entry))


def is_retryable_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)

    if status_code == 429:
        return True

    if status_code is not None and 500 <= status_code <= 599:
        return True

    error_name = type(exc).__name__.lower()

    if "timeout" in error_name:
        return True

    return False


def get_retry_delay(exc: Exception, attempt: int) -> float:
    retry_after = getattr(exc, "headers", {}).get("retry-after")

    if retry_after:
        try:
            return float(retry_after)
        except (ValueError, TypeError):
            pass

    base_delay = 2 ** attempt
    jitter = random.uniform(0, 0.25)

    return base_delay + jitter


def call_model(
    client: OpenAI,
    model: str,
    prompt: str,
    *,
    repair: bool,
) -> str:
    for attempt in range(MAX_RETRIES + 1):
        start = time.perf_counter()

        try:
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "user",
                        "content": prompt,
                    }
                ],
            )

            duration_ms = int((time.perf_counter() - start) * 1000)

            usage = response.usage

            input_tokens = usage.prompt_tokens if usage else 0
            output_tokens = usage.completion_tokens if usage else 0

            log_model_call(
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                duration_ms=duration_ms,
                repair=repair,
            )

            return response.choices[0].message.content or ""

        except Exception as exc:
            if not is_retryable_error(exc) or attempt >= MAX_RETRIES:
                raise

            delay = get_retry_delay(exc, attempt)
            time.sleep(delay)


@app.post("/triage", response_model=TriageResponse)
def triage(request: TriageRequest):
    # Kill switch
    if os.getenv("LLM_ENABLED", "true").lower() == "false":
        return TriageResponse(
            category="other",
            urgency="normal",
            confidence=0.0,
            reason="LLM processing is disabled by configuration.",
        )

    # Local deterministic stub
    if os.getenv("LLM_STUB") == "1":
        return TriageResponse(
            category="billing",
            urgency="normal",
            confidence=0.95,
            reason="The message is about a billing issue.",
        )

    api_key = os.getenv("LLM_API_KEY")
    base_url = os.getenv("LLM_BASE_URL")
    model = os.getenv("LLM_MODEL")

    if not api_key:
        return JSONResponse(
            status_code=500,
            content={"detail": "LLM_API_KEY is not configured"},
        )

    client = OpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=30.0,
        max_retries=0,
    )

    prompt = build_prompt(request.text)

    try:
        content = call_model(
            client,
            model,
            prompt,
            repair=False,
        )
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)

        if status_code in (400, 401, 403):
            return JSONResponse(
                status_code=status_code,
                content={"detail": "LLM request failed"},
            )

        return JSONResponse(
            status_code=502,
            content={"detail": "LLM request failed after retries"},
        )

    try:
        return parse_and_validate(content)
    except (json.JSONDecodeError, ValueError):
        pass

    # One repair attempt
    repair_prompt = build_repair_prompt(request.text, content)

    try:
        repaired_content = call_model(
            client,
            model,
            repair_prompt,
            repair=True,
        )
    except Exception as exc:
        status_code = getattr(exc, "status_code", None)

        if status_code in (400, 401, 403):
            return JSONResponse(
                status_code=status_code,
                content={"detail": "LLM repair request failed"},
            )

        quarantine_response(content)

        return JSONResponse(
            status_code=502,
            content={
                "detail": "LLM repair request failed after retries"
            },
        )

    try:
        return parse_and_validate(repaired_content)
    except (json.JSONDecodeError, ValueError):
        quarantine_response(repaired_content)

        return JSONResponse(
            status_code=502,
            content={
                "detail": "LLM response could not be validated after one repair attempt"
            },
        )