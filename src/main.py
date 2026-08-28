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


def build_prompt(text: str) -> str:
    prompt = PROMPT_PATH.read_text(encoding="utf-8")
    return prompt.replace("{text}", text)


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

    content = response.choices[0].message.content

    return TriageResponse.model_validate_json(content)