import json

import requests
from django.conf import settings

from .review_summary import review_summary


def ai_available():
    return bool(settings.REVIEW_AI_MODEL and settings.REVIEW_AI_API_KEY)


def draft_review_brief(comparison, report):
    summary = review_summary(comparison, report)
    # Only fixed status codes and aggregate counts leave the workbench.
    evidence = {key: summary[key] for key in ("state", "pending", "blocked", "reviewed", "passed")}
    evidence["comparison_kind"] = comparison.kind
    response = requests.post(
        "https://api.openai.com/v1/responses",
        json={
            "model": settings.REVIEW_AI_MODEL,
            "store": False,
            "max_output_tokens": 800,
            "instructions": (
                "Write a brief for a university data release reviewer. Use only the supplied aggregate counts and "
                "workflow state. State what the reviewer should check next. Never infer causes, claim unpublished "
                "figures were verified, recommend overriding a block, or authorise publication. Use plain text."
            ),
            "input": json.dumps(evidence),
            "text": {"format": {
                "type": "json_schema", "name": "release_review_brief", "strict": True,
                "schema": {
                    "type": "object", "additionalProperties": False,
                    "properties": {"summary": {"type": "string"}, "next_check": {"type": "string"}},
                    "required": ["summary", "next_check"],
                },
            }},
        },
        headers={"Authorization": f"Bearer {settings.REVIEW_AI_API_KEY}"},
        timeout=(3, 15),
    )
    response.raise_for_status()
    body = response.json()
    if body.get("status") != "completed":
        return None
    for item in body.get("output", []):
        if item.get("type") != "message":
            continue
        for content in item.get("content", []):
            if content.get("type") != "output_text":
                continue
            result = json.loads(content["text"])
            if isinstance(result, dict) and all(
                isinstance(result.get(key), str) and 0 < len(result[key]) <= 1200 for key in ("summary", "next_check")
            ):
                return result
    return None
