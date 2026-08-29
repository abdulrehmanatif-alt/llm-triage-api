# LLM Triage API

A production-minded FastAPI service that classifies support tickets using an LLM and returns validated, structured triage results.

The project focuses on making LLM output safer and more predictable through schema validation, a single repair attempt, quarantine of unrecoverable responses, retry handling, timeouts, token/cost logging, and a configuration-based kill switch.

## Features

* FastAPI `/triage` endpoint
* Pydantic request and response validation
* Four ticket categories:

  * `billing`
  * `bug`
  * `feature`
  * `other`
* Three urgency levels:

  * `low`
  * `normal`
  * `high`
* Versioned prompts (`prompt_v1.txt`)
* Separate versioned repair prompt
* Local deterministic stub mode
* JSON parsing and Pydantic validation
* One automatic repair attempt for invalid LLM output
* Quarantine of responses that remain invalid
* Retry handling for:

  * HTTP 429
  * HTTP 5xx
  * timeout errors
* Exponential backoff with jitter
* Support for `Retry-After`
* 30-second LLM client timeout
* Token and latency logging
* Repair-call logging
* Configuration-based LLM kill switch
* Automated 8-case evaluation suite

## Architecture

```text
Client
  |
  v
POST /triage
  |
  +--> Kill switch enabled?
  |       |
  |       +--> Yes --> deterministic "other" response
  |
  +--> Stub mode?
  |       |
  |       +--> Yes --> deterministic local response
  |
  v
Build versioned prompt
  |
  v
LLM request
  |
  +--> Retryable failure?
  |       |
  |       +--> Retry with backoff
  |
  v
Parse JSON
  |
  +--> Valid?
  |       |
  |       +--> Yes --> Pydantic validation --> response
  |
  v
One repair attempt
  |
  +--> Valid?
  |       |
  |       +--> Yes --> Pydantic validation --> response
  |
  v
Quarantine invalid response
  |
  v
502 error
```

## Project Structure

```text
llm-triage-api/
├── evals/
│   ├── __init__.py
│   ├── cases.json
│   └── run_evals.py
├── quarantine/
│   └── ignored failure artifacts
├── src/
│   ├── __init__.py
│   ├── main.py
│   └── llm/
│       ├── hello.py
│       ├── prompt_v1.txt
│       ├── repair_prompt_v1.txt
│       └── schema.py
├── .env.example
├── .gitignore
├── JOB-CARD.md
├── requirements.txt
└── README.md
```

## Requirements

* Python 3.10+
* An OpenAI-compatible LLM API
* API credentials for the selected provider

The default example configuration uses OpenRouter.

## Setup

### 1. Clone the repository

```bash
git clone https://github.com/abdulrehmanatif-alt/llm-triage-api.git
cd llm-triage-api
```

### 2. Create a virtual environment

Windows:

```bash
python -m venv .venv
.venv\Scripts\activate
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Configure environment variables

Create a `.env` file based on `.env.example`:

```env
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_API_KEY=your_api_key_here
LLM_MODEL=openrouter/free
LLM_ENABLED=true
LLM_STUB=0
```

Never commit `.env` or real API credentials.

## Running the API

Start the FastAPI application with:

```bash
python -m uvicorn src.main:app --reload
```

The API will be available at:

```text
http://127.0.0.1:8000
```

Interactive API documentation is available through FastAPI's generated Swagger UI at:

```text
http://127.0.0.1:8000/docs
```

## API Usage

### Endpoint

```http
POST /triage
```

### Request

```json
{
  "text": "I was charged twice for my subscription."
}
```

### Example response

```json
{
  "category": "billing",
  "urgency": "normal",
  "confidence": 0.94,
  "reason": "The user reports a duplicate subscription charge."
}
```

The response is validated against the Pydantic `TriageResponse` schema before being returned.

## Input Validation

The request schema requires:

* `text` to contain at least 1 character
* `text` to contain no more than 2000 characters

Invalid requests are rejected by FastAPI/Pydantic before reaching the LLM.

## LLM Output Validation

The model is instructed to return JSON containing exactly:

```json
{
  "category": "billing|bug|feature|other",
  "urgency": "low|normal|high",
  "confidence": 0.0,
  "reason": "brief explanation"
}
```

The application then:

1. Parses the response as JSON.
2. Validates it using Pydantic.
3. If validation fails, sends the invalid output to the repair prompt once.
4. Validates the repaired output.
5. If repair also fails, stores the response in `quarantine/` and returns HTTP 502.

This prevents malformed LLM output from silently reaching API consumers.

## Retry Policy

The LLM client is configured with a 30-second timeout.

The application retries failures considered transient:

* HTTP 429
* HTTP 500–599
* Timeout errors

Up to three retries are allowed after the initial request.

Retry delays use exponential backoff with jitter. If the provider supplies a `Retry-After` header, that value is preferred when it can be parsed.

Non-retryable errors such as authentication or permission failures are returned immediately.

## Kill Switch

LLM processing can be disabled through:

```env
LLM_ENABLED=false
```

When disabled, `/triage` does not call the LLM and instead returns a safe deterministic response:

```json
{
  "category": "other",
  "urgency": "normal",
  "confidence": 0.0,
  "reason": "LLM processing is disabled by configuration."
}
```

This provides an operational fallback when LLM processing needs to be stopped.

## Stub Mode

For local deterministic testing:

```env
LLM_STUB=1
```

Stub mode avoids external LLM calls and returns a fixed valid response.

This is useful for:

* API development
* schema testing
* offline evaluation
* avoiding unnecessary API usage

Set it back to:

```env
LLM_STUB=0
```

when testing the real provider.

## Logging

Each successful LLM call logs structured information including:

* prompt version
* model
* input tokens
* output tokens
* duration
* whether the call was a repair request

Example:

```json
{
  "prompt_version": "v1",
  "model": "test-model",
  "input_tokens": 10,
  "output_tokens": 5,
  "duration_ms": 0,
  "repair": false
}
```

The token counts provide the basic usage data needed for monitoring model consumption and estimating cost.

## Evaluation

The project includes eight deterministic evaluation cases in:

```text
evals/cases.json
```

Run them with:

```bash
python -m evals.run_evals
```

### Results

```text
=== Eval summary ===
Passed: 8/8
All evals passed.
```

The evaluation suite covers:

| Case | Scenario                                 | Result |
| ---- | ---------------------------------------- | ------ |
| 1    | Billing issue / API contract             | PASS   |
| 2    | Bug report / API contract                | PASS   |
| 3    | Feature request / API contract           | PASS   |
| 4    | Other request / API contract             | PASS   |
| 5    | Urgent billing / API contract            | PASS   |
| 6    | Invalid JSON → repair succeeds           | PASS   |
| 7    | Invalid JSON → repair fails → quarantine | PASS   |
| 8    | Kill switch                              | PASS   |

Cases 6 and 7 use a fake OpenAI client so repair and quarantine behavior can be tested deterministically without making real API calls.

Cases 1–5 run against the local stub and therefore validate the endpoint and output contract rather than measuring real-world LLM classification accuracy.

## Development Stages

The project was developed incrementally:

| Stage   | Work                                                |
| ------- | --------------------------------------------------- |
| Stage 0 | Job card, provider configuration, environment setup |
| Stage 1 | `/triage`, Pydantic schemas, stub mode              |
| Stage 2 | Versioned prompt and real model integration         |
| Stage 3 | Parse, validate, repair once, quarantine            |
| Stage 4 | Timeout, retries, logging, kill switch              |
| Stage 5 | Evaluation suite, documentation, GitHub publication |

## Limitations

This project is intentionally small and production-minded rather than production-complete.

Current limitations include:

* No persistent database for logs or usage metrics.
* Token logging does not currently calculate monetary cost.
* The retry policy uses a simple local backoff implementation.
* The quarantine directory is filesystem-based rather than backed by durable storage.
* No authentication or authorization is implemented for the API.
* No rate limiting is implemented.
* The evaluation suite does not measure real LLM classification accuracy because the main classification cases use deterministic stub mode.
* The application currently uses synchronous request handling.
* No automated deployment pipeline is included.

## Security Notes

* API credentials belong in `.env`.
* `.env` is excluded through `.gitignore`.
* `.venv` is excluded from version control.
* Quarantine artifacts are excluded from version control.
* `.env.example` contains configuration placeholders only.

## License

No license has been added yet.
