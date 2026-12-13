"""Second opinion from Gemini for images the local models are unsure about.

Uses the same child-safety prompt as the original SafeSurf backend. Without an API
key the service fails closed: uncertain images stay blurred (decision "uncertain").
"""
from __future__ import annotations

import base64
import json
import re
from typing import Optional

import httpx

PROMPT = ("You are a child safety AI. Analyze this image for content inappropriate for children. "
          'Respond ONLY with JSON: { "isSafe": boolean, "category": "safe"|"violence"|"nudity", '
          '"reason": "string" }')
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
SAFETY_OFF = [{"category": c, "threshold": "BLOCK_NONE"} for c in (
    "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")]


class EscalationError(Exception):
    pass


class GeminiEscalator:
    def __init__(self, api_key: str, model: str, timeout_s: float, client: Optional[httpx.AsyncClient] = None):
        self.api_key, self.model = api_key, model
        self.client = client or httpx.AsyncClient(timeout=timeout_s)

    async def classify(self, image: bytes, mime_type: str) -> dict:
        body = {
            "contents": [{"parts": [
                {"text": PROMPT},
                {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image).decode()}},
            ]}],
            "safetySettings": SAFETY_OFF,
        }
        try:
            r = await self.client.post(URL.format(model=self.model), json=body,
                                       headers={"x-goog-api-key": self.api_key})
        except httpx.HTTPError as exc:
            raise EscalationError(f"Gemini unreachable: {exc}") from exc
        if r.status_code != 200:
            raise EscalationError(f"Gemini answered {r.status_code}")
        try:
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(re.sub(r"```json|```", "", text).strip())
            category = data.get("category", "safe")
            safe = bool(data["isSafe"])
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise EscalationError("Gemini answer was not a verdict") from exc
        if safe:
            return {"decision": "safe", "category": "safe", "reason": data.get("reason", "")}
        return {"decision": "block", "category": category if category in ("nudity", "violence") else "unsafe",
                "reason": data.get("reason", "")}
