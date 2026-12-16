"""Minimal, dependency-free LLM client (OpenAI or Anthropic) + the narrative helper.

Configuration (environment or a `.env` file in the project root):
  OPENAI_API_KEY / ANTHROPIC_API_KEY   key for the provider
  CHARTABS_LLM_PROVIDER                "openai" | "anthropic" (default: whichever key exists)
  CHARTABS_LLM_MODEL                   model name (defaults in config.LLM_DEFAULT_MODELS)
  CHARTABS_LLM_PRICE                   "in,out" USD per million tokens, for cost reporting
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Dict, Optional, Tuple

from . import config as C


def load_dotenv() -> None:
    p = C.ROOT / ".env"
    if not p.exists():
        return
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip().removeprefix("export ").strip(), v.strip().strip('"').strip("'"))


class LLMClient:
    def __init__(self, transport: Optional[Callable[[str, Dict, Dict], Dict]] = None):
        load_dotenv()
        self.provider = C.LLM_PROVIDER or os.environ.get("CHARTABS_LLM_PROVIDER") or (
            "openai" if os.environ.get("OPENAI_API_KEY") else "anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "")
        if not self.provider:
            raise RuntimeError("No LLM configured: set OPENAI_API_KEY or ANTHROPIC_API_KEY (env or .env).")
        self.model = os.environ.get("CHARTABS_LLM_MODEL") or C.LLM_MODEL or C.LLM_DEFAULT_MODELS[self.provider]
        price = os.environ.get("CHARTABS_LLM_PRICE")
        self.price = tuple(float(x) for x in price.split(",")) if price else C.LLM_PRICE.get(self.model, (0.0, 0.0))
        self.transport = transport or self._http

    def _http(self, url: str, headers: Dict, body: Dict) -> Dict:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=int(os.environ.get("CHARTABS_LLM_TIMEOUT", "300"))) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 529) and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"{self.provider} HTTP {e.code}: {e.read()[:300]!r}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"{self.provider} unreachable: {e}") from None

    def complete(self, system: str, user: str, max_tokens: int = 4000, json_mode: bool = True) -> Tuple[str, Dict]:
        t0 = time.perf_counter()
        if self.provider == "openai":
            body = {"model": self.model, "max_completion_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if re.match(r"(gpt-[5-9]|o\d)", self.model):
                # reasoning models: no temperature; control hidden reasoning via effort, and
                # leave headroom because reasoning tokens count against the completion budget
                body["reasoning_effort"] = C.LLM_REASONING_EFFORT
                body["max_completion_tokens"] = max_tokens * 4
            else:
                body["temperature"] = 0
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            r = self.transport("https://api.openai.com/v1/chat/completions",
                               {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                                "Content-Type": "application/json"}, body)
            text = r["choices"][0]["message"]["content"]
            tin, tout = r["usage"]["prompt_tokens"], r["usage"]["completion_tokens"]   # includes reasoning tokens
        else:
            body = {"model": self.model, "temperature": 0, "max_tokens": max_tokens, "system": system,
                    "messages": [{"role": "user", "content": user}]}
            r = self.transport("https://api.anthropic.com/v1/messages",
                               {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01",
                                "content-type": "application/json"}, body)
            text = "".join(b.get("text", "") for b in r["content"])
            tin, tout = r["usage"]["input_tokens"], r["usage"]["output_tokens"]
        usage = {"model": self.model, "provider": self.provider, "tokens_in": tin, "tokens_out": tout,
                 "reasoning_tokens": (r.get("usage", {}).get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
                 "cost_usd": round(tin / 1e6 * self.price[0] + tout / 1e6 * self.price[1], 6),
                 "latency_ms": round((time.perf_counter() - t0) * 1000, 1)}
        return text, usage


NARRATE_SYSTEM = """You summarise a computed clinical-record review for a reviewer.
Rules: use ONLY facts and numbers present in the report; never compute new numbers; keep every
range and every 'cannot be determined'; cite with the report's existing [DOC:Lnn] references;
at most 8 sentences; plain prose."""


def narrate(question: str, report_md: str) -> Tuple[str, Dict]:
    text, usage = LLMClient().complete(NARRATE_SYSTEM, f"Question: {question}\n\nReport:\n{report_md}",
                                       max_tokens=700, json_mode=False)
    return text.strip(), usage
