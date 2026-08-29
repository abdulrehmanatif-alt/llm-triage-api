import json
import os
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


@app.post("/triage", response_model=TriageResponse)
def triage(request: TriageRequest):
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
    )

    prompt = build_prompt(request.text)

    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": prompt,
            }
        ],
    )

    content = response.choices[0].message.content or ""

    try:
        return parse_and_validate(content)
    except (json.JSONDecodeError, ValueError):
        pass

    # One repair attempt
    repair_prompt = build_repair_prompt(request.text, content)

    repair_response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": repair_prompt,
            }
        ],
    )

    repaired_content = repair_response.choices[0].message.content or ""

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