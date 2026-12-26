"""Gemini (main) and any OpenAI-compatible service (optional backup, such as Groq)."""

from __future__ import annotations

import json
import re

from .base import Busy, DayLimit, Request


def _wait_from(text: str) -> float:
    m = re.search(r"retry(?:Delay|\s+in|-after)\W+(\d+(?:\.\d+)?)", text, re.I)
    return float(m[1]) if m else 0.0


class Gemini:
    name = "gemini"
    reads_pdf = True

    def __init__(self, key: str, model: str, rpm: int, rpd: int):
        from google import genai

        self.client = genai.Client(api_key=key)
        self.model, self.rpm, self.rpd = model, rpm, rpd

    def generate(self, r: Request) -> str:
        from google.genai import errors, types

        parts = [types.Part.from_text(text=r.prompt)]
        if r.pdf:
            parts.insert(0, types.Part.from_bytes(data=r.pdf, mime_type="application/pdf"))
        try:
            res = self.client.models.generate_content(
                model=self.model,
                contents=[types.Content(role="user", parts=parts)],
                config=types.GenerateContentConfig(
                    system_instruction=r.system,
                    temperature=0.2,
                    response_mime_type="application/json",
                    response_json_schema=r.schema,
                    http_options=types.HttpOptions(timeout=180_000),
                ),
            )
        except errors.APIError as e:
            text = str(e)
            if e.code == 429:
                if re.search(r"per_?day", text, re.I):
                    raise DayLimit("Gemini free daily limit reached") from e
                raise Busy("Gemini asked us to slow down", _wait_from(text)) from e
            if e.code in (500, 502, 503, 504):
                raise Busy(f"Gemini is busy ({e.code})") from e
            raise
        return res.text or ""


class OpenAICompatible:
    name = "backup"
    reads_pdf = False

    def __init__(self, key: str, base_url: str, model: str, rpm: int, rpd: int):
        from openai import OpenAI

        self.client = OpenAI(api_key=key, base_url=base_url, timeout=180, max_retries=0)
        self.model, self.rpm, self.rpd = model, rpm, rpd

    def generate(self, r: Request) -> str:
        import openai

        prompt = f"{r.prompt}\n\nReturn only JSON that fits this schema:\n{json.dumps(r.schema)}"
        try:
            res = self.client.chat.completions.create(
                model=self.model,
                temperature=0.2,
                response_format={"type": "json_object"},
                messages=[{"role": "system", "content": r.system}, {"role": "user", "content": prompt}],
            )
        except openai.RateLimitError as e:
            if re.search(r"per day|\bRPD\b|\bTPD\b", str(e), re.I):
                raise DayLimit("backup free daily limit reached") from e
            raise Busy("backup asked us to slow down", _wait_from(str(e))) from e
        except (openai.APIConnectionError, openai.InternalServerError) as e:
            raise Busy("backup is busy") from e
        return res.choices[0].message.content or ""
