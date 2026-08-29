import json
import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.main import app


CASES_PATH = Path(__file__).parent / "cases.json"


class FakeUsage:
    prompt_tokens = 10
    completion_tokens = 5


class FakeMessage:
    def __init__(self, content):
        self.content = content


class FakeChoice:
    def __init__(self, content):
        self.message = FakeMessage(content)


class FakeResponse:
    def __init__(self, content):
        self.choices = [FakeChoice(content)]
        self.usage = FakeUsage()


class FakeCompletions:
    def __init__(self, responses):
        self.responses = iter(responses)

    def create(self, **kwargs):
        return FakeResponse(next(self.responses))


class FakeChat:
    def __init__(self, responses):
        self.completions = FakeCompletions(responses)


class FakeOpenAI:
    def __init__(self, responses):
        self.chat = FakeChat(responses)


def load_cases():
    with open(CASES_PATH, "r", encoding="utf-8") as file:
        return json.load(file)


def run_basic_cases(cases):
    print("\n=== Basic classification cases ===")

    os.environ["LLM_STUB"] = "1"
    os.environ["LLM_ENABLED"] = "true"

    client = TestClient(app)
    passed = 0

    for case in cases:
        response = client.post(
            "/triage",
            json={"text": case["input"]},
        )

        data = response.json()

        valid_schema = (
            response.status_code == 200
            and data.get("category") in {"billing", "bug", "feature", "other"}
            and data.get("urgency") in {"low", "normal", "high"}
            and 0.0 <= data.get("confidence", -1) <= 1.0
            and isinstance(data.get("reason"), str)
        )

        if valid_schema:
            passed += 1
            print(f"PASS  Case {case['id']}: {case['name']}")
        else:
            print(f"FAIL  Case {case['id']}: {case['name']}")
            print(f"      Response: {data}")

    return passed


def run_repair_success_case(cases):
    print("\n=== Repair success case ===")

    case = next(case for case in cases if case["id"] == 6)

    os.environ["LLM_STUB"] = "0"
    os.environ["LLM_ENABLED"] = "true"
    os.environ["LLM_API_KEY"] = "test-key"
    os.environ["LLM_MODEL"] = "test-model"
    os.environ["LLM_BASE_URL"] = "https://example.com/v1"

    fake_client = FakeOpenAI(
        [
            '{"category": "billing", "urgency": "normal"',
            '{"category": "billing", "urgency": "normal", "confidence": 0.9, "reason": "The message concerns invoice access."}',
        ]
    )

    with patch("src.main.OpenAI", return_value=fake_client):
        client = TestClient(app)

        response = client.post(
            "/triage",
            json={"text": case["input"]},
        )

    data = response.json()

    passed = (
        response.status_code == 200
        and data["category"] == "billing"
        and data["urgency"] == "normal"
        and data["confidence"] == 0.9
    )

    if passed:
        print(f"PASS  Case {case['id']}: {case['name']}")
        return 1

    print(f"FAIL  Case {case['id']}: {case['name']}")
    print(f"      Response: {data}")
    return 0


def run_repair_failure_case(cases):
    print("\n=== Repair failure + quarantine case ===")

    case = next(case for case in cases if case["id"] == 7)

    os.environ["LLM_STUB"] = "0"
    os.environ["LLM_ENABLED"] = "true"
    os.environ["LLM_API_KEY"] = "test-key"
    os.environ["LLM_MODEL"] = "test-model"
    os.environ["LLM_BASE_URL"] = "https://example.com/v1"

    quarantine_dir = Path(__file__).parent.parent / "quarantine"
    existing_files = set(quarantine_dir.glob("failure_*.txt"))

    fake_client = FakeOpenAI(
        [
            '{"category": "billing"',
            '{"category": "not-valid", "urgency": "normal", "confidence": 0.5, "reason": "Invalid category."}',
        ]
    )

    with patch("src.main.OpenAI", return_value=fake_client):
        client = TestClient(app)

        response = client.post(
            "/triage",
            json={"text": case["input"]},
        )

    new_files = set(quarantine_dir.glob("failure_*.txt")) - existing_files

    passed = (
        response.status_code == 502
        and "could not be validated" in response.json().get("detail", "")
        and len(new_files) == 1
    )

    if passed:
        print(f"PASS  Case {case['id']}: {case['name']}")
        return 1

    print(f"FAIL  Case {case['id']}: {case['name']}")
    print(f"      Status: {response.status_code}")
    print(f"      Response: {response.json()}")
    return 0


def run_kill_switch_case(cases):
    print("\n=== Kill switch case ===")

    case = next(case for case in cases if case["id"] == 8)

    os.environ["LLM_STUB"] = "0"
    os.environ["LLM_ENABLED"] = "false"

    client = TestClient(app)

    response = client.post(
        "/triage",
        json={"text": case["input"]},
    )

    data = response.json()

    passed = (
        response.status_code == 200
        and data["category"] == "other"
        and data["urgency"] == "normal"
        and data["confidence"] == 0.0
    )

    if passed:
        print(f"PASS  Case 8: {case['name']}")
        return 1

    print(f"FAIL  Case 8: {case['name']}")
    print(f"      Response: {data}")
    return 0


def main():
    cases = load_cases()

    basic_cases = [case for case in cases if case["id"] in (1, 2, 3, 4, 5)]

    passed = 0
    total = 8

    passed += run_basic_cases(basic_cases)
    passed += run_repair_success_case(cases)
    passed += run_repair_failure_case(cases)
    passed += run_kill_switch_case(cases)

    os.environ["LLM_STUB"] = "1"
    os.environ["LLM_ENABLED"] = "true"

    print("\n=== Eval summary ===")
    print(f"Passed: {passed}/{total}")

    if passed == total:
        print("All evals passed.")
    else:
        print("Some evals failed.")


if __name__ == "__main__":
    main()