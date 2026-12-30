"""Gemini Reviewer and Verifier agents with tool calling, batching, and retries."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Callable

from dotenv import load_dotenv
from google import genai
from google.genai import types

from clause_splitter import Clause

load_dotenv()

DEFAULT_MODEL = "gemini-helium"
DEFAULT_BATCH_SIZE = 4
MAX_RETRIES = 2
REQUEST_TIMEOUT_MS = 90_000


def get_config() -> tuple[str, str]:
    """Load (api_key, model_name) from environment/.env or Streamlit secrets."""
    load_dotenv(override=True)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    model_name = os.getenv("GEMINI_MODEL", "").strip()

    try:
        import streamlit as st

        if not api_key and "GEMINI_API_KEY" in st.secrets:
            api_key = str(st.secrets["GEMINI_API_KEY"]).strip()
        if not model_name and "GEMINI_MODEL" in st.secrets:
            model_name = str(st.secrets["GEMINI_MODEL"]).strip()
    except Exception:
        # Not running inside Streamlit runtime or no secrets.toml present
        pass

    return api_key, model_name or DEFAULT_MODEL


def load_playbook(path: str | Path = "playbook.json") -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _extract_json(text: str) -> dict:
    """Extract JSON object from model text response safely."""
    cleaned = (text or "").strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise


def _is_rate_limit_or_transient(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "429",
            "resource_exhausted",
            "rate limit",
            "quota",
            "503",
            "504",
            "deadline_exceeded",
            "unavailable",
            "timeout",
        )
    )


def _call_with_retry(fn: Callable[[], object]) -> object:
    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            if _is_rate_limit_or_transient(exc) and attempt < MAX_RETRIES - 1:
                time.sleep(2 ** (attempt + 1))
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _chunk(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), max(1, size))]


REVIEWER_SYSTEM_PROMPT = """You are a careful contract redlining Reviewer Agent acting on behalf of Zycus Inc. ("Customer").

Before analyzing any clauses, you MUST call the `get_playbook_rules` tool to fetch the contract playbook rules.

For each clause provided:
1. Check the clause against EVERY relevant playbook rule returned by `get_playbook_rules`.
2. Also note if a clause is materially ambiguous or introduces a significant legal/commercial risk with no matching playbook rule.
3. For every deviation found, return:
   - `rule_id`: exact rule ID (e.g. "PB-01")
   - `quote`: EXACT verbatim substring copied from the clause text (no paraphrasing, no ellipses)
   - `severity`: "minor", "moderate", or "serious"
   - `reason`: concise explanation of how it deviates from the playbook rule
   - `replacement_language`: specific redline replacement text for the quoted portion
4. Also provide `suggested_clause_replacement`: the complete revised clause text with your redlines applied (empty string if no deviation).
5. List `covered_rule_ids`: every playbook rule ID whose topic is addressed in this clause (whether compliant or non-compliant).
6. Do NOT include any self-rated confidence score.

Return ONLY valid JSON matching this exact schema:
{
  "clauses": [
    {
      "clause_id": "C1",
      "covered_rule_ids": ["PB-02", "PB-03"],
      "ambiguous": false,
      "risky_no_matching_rule": false,
      "findings": [
        {
          "rule_id": "PB-02",
          "quote": "exact verbatim text from clause",
          "severity": "moderate",
          "reason": "why this deviates",
          "replacement_language": "proposed replacement phrase"
        }
      ],
      "suggested_clause_replacement": "full revised clause text or empty string"
    }
  ]
}"""


VERIFIER_SYSTEM_PROMPT = """You are an independent contract redlining Verifier Agent acting on behalf of Zycus Inc. ("Customer").

Your job is to:
1. Independently CHALLENGE every finding produced by the Reviewer Agent. Decide whether each finding is genuinely a deviation under the playbook rule (`"agree"`), a false positive (`"disagree"`), or unclear (`"uncertain"`).
2. Independently CHECK every clause the Reviewer passed (no findings) to see if the Reviewer missed any playbook violation, ambiguous language, or significant risk with no matching playbook rule.
3. Do NOT blindly trust the Reviewer. Do NOT include any self-rated confidence score.
4. For any `missed_issues`, include `rule_id` (or `"NO_RULE"`), exact verbatim `quote`, `severity`, `reason`, and `replacement_language`.

Return ONLY valid JSON matching this exact schema:
{
  "clauses": [
    {
      "clause_id": "C1",
      "overall_status": "agree_no_issue" | "agree_deviation" | "disagree" | "issue_found" | "needs_review",
      "covered_rule_ids": ["PB-02", "PB-03"],
      "ambiguous": false,
      "risky_no_matching_rule": false,
      "challenges": [
        {
          "rule_id": "PB-02",
          "verdict": "agree" | "disagree" | "uncertain",
          "reason": "concise independent reasoning"
        }
      ],
      "missed_issues": [],
      "suggested_clause_replacement": "optional improved full clause replacement or empty string",
      "notes": "brief summary"
    }
  ]
}"""


def _build_get_playbook_rules_tool(playbook: dict) -> Callable[[], dict]:
    def get_playbook_rules() -> dict:
        """Return the contract playbook rules to evaluate clauses against."""
        return {
            "playbook_name": playbook.get("name", "Contract Playbook"),
            "rules": [
                {
                    "id": r["id"],
                    "topic": r["topic"],
                    "rule": r["rule"],
                    "why_it_matters": r.get("why_it_matters", ""),
                }
                for r in playbook.get("rules", [])
            ],
        }

    return get_playbook_rules


def _run_reviewer_batch(
    client: genai.Client,
    model_name: str,
    batch: list[Clause],
    playbook: dict,
) -> tuple[dict[str, dict], bool]:
    """Run Reviewer agent on a batch of clauses using the get_playbook_rules tool."""
    get_playbook_rules = _build_get_playbook_rules_tool(playbook)
    tool_used = False

    decl = types.FunctionDeclaration(
        name="get_playbook_rules",
        description="Fetch the standard contract playbook rules for evaluating clauses.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    )
    config = types.GenerateContentConfig(
        system_instruction=REVIEWER_SYSTEM_PROMPT,
        tools=[types.Tool(function_declarations=[decl])],
        temperature=0.1,
    )

    clauses_payload = [
        {"clause_id": c.id, "heading": c.heading, "text": c.text}
        for c in batch
    ]
    user_prompt = (
        "Review the following contract clauses. First call `get_playbook_rules` to retrieve "
        "the playbook, then return ONLY the JSON object specified in your instructions.\n\n"
        f"{json.dumps(clauses_payload, indent=2)}"
    )

    contents: list[types.Content] = [
        types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)])
    ]

    final_text = ""
    for _ in range(4):  # max tool-call roundtrips
        response = _call_with_retry(
            lambda: client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        )
        fn_calls = getattr(response, "function_calls", None) or []
        if fn_calls:
            model_content = response.candidates[0].content
            contents.append(model_content)
            response_parts = []
            for fc in fn_calls:
                if fc.name == "get_playbook_rules":
                    tool_used = True
                    result = get_playbook_rules()
                else:
                    result = {"error": f"Unknown tool: {fc.name}"}
                response_parts.append(
                    types.Part.from_function_response(name=fc.name, response=result)
                )
            contents.append(types.Content(role="user", parts=response_parts))
            continue

        final_text = response.text or ""
        break

    parsed = _extract_json(final_text)
    by_id: dict[str, dict] = {}
    for item in parsed.get("clauses", []):
        cid = str(item.get("clause_id", "")).strip()
        if cid:
            by_id[cid] = item
    return by_id, tool_used


def _run_verifier_batch(
    client: genai.Client,
    model_name: str,
    batch: list[Clause],
    reviewer_by_id: dict[str, dict],
    playbook: dict,
) -> dict[str, dict]:
    """Run Verifier agent independently on a batch of clauses and Reviewer findings."""
    config = types.GenerateContentConfig(
        system_instruction=VERIFIER_SYSTEM_PROMPT,
        response_mime_type="application/json",
        temperature=0.1,
    )

    playbook_rules = [
        {
            "id": r["id"],
            "topic": r["topic"],
            "rule": r["rule"],
            "why_it_matters": r.get("why_it_matters", ""),
        }
        for r in playbook.get("rules", [])
    ]

    bundle = [
        {
            "clause_id": c.id,
            "heading": c.heading,
            "text": c.text,
            "reviewer_output": reviewer_by_id.get(c.id, {"findings": []}),
        }
        for c in batch
    ]

    user_prompt = (
        "Playbook rules:\n"
        f"{json.dumps(playbook_rules, indent=2)}\n\n"
        "Independently verify the Reviewer output for every clause below "
        "(both clauses with findings and clauses the Reviewer passed). "
        "Return ONLY valid JSON matching your schema.\n\n"
        f"{json.dumps(bundle, indent=2)}"
    )

    response = _call_with_retry(
        lambda: client.models.generate_content(
            model=model_name,
            contents=user_prompt,
            config=config,
        )
    )
    parsed = _extract_json(response.text or "")
    by_id: dict[str, dict] = {}
    for item in parsed.get("clauses", []):
        cid = str(item.get("clause_id", "")).strip()
        if cid:
            by_id[cid] = item
    return by_id


def analyze_clauses(
    clauses: list[Clause],
    playbook: dict,
    api_key: str,
    model_name: str,
    batch_size: int = DEFAULT_BATCH_SIZE,
    progress_callback: Callable[[float, str], None] | None = None,
) -> tuple[dict[str, dict], dict[str, dict], dict[str, str], dict]:
    """Run Reviewer and Verifier agents over all clauses in batches.

    Returns (reviewer_by_id, verifier_by_id, errors_by_id, metadata).
    """
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
    )
    reviewable = [c for c in clauses if not c.is_preamble]
    batches = _chunk(reviewable, batch_size)

    reviewer_by_id: dict[str, dict] = {}
    verifier_by_id: dict[str, dict] = {}
    errors_by_id: dict[str, str] = {}
    tool_calls_made = 0

    total_steps = max(1, len(batches) * 2)
    step = 0

    # Stage 1: Reviewer agent
    for idx, batch in enumerate(batches, start=1):
        if progress_callback:
            progress_callback(step / total_steps, f"Reviewer agent checking batch {idx}/{len(batches)}...")
        try:
            batch_out, used_tool = _run_reviewer_batch(client, model_name, batch, playbook)
            if used_tool:
                tool_calls_made += 1
            reviewer_by_id.update(batch_out)
        except Exception as exc:
            err = f"Reviewer error: {exc}"
            for c in batch:
                errors_by_id[c.id] = err
        step += 1

    # Stage 2: Verifier agent (only for batches that didn't already fail in Reviewer)
    for idx, batch in enumerate(batches, start=1):
        if progress_callback:
            progress_callback(step / total_steps, f"Verifier agent checking batch {idx}/{len(batches)}...")
        eligible = [c for c in batch if c.id not in errors_by_id]
        if eligible:
            try:
                batch_ver = _run_verifier_batch(client, model_name, eligible, reviewer_by_id, playbook)
                verifier_by_id.update(batch_ver)
            except Exception as exc:
                err = f"Verifier error: {exc}"
                for c in eligible:
                    errors_by_id[c.id] = err
        step += 1

    if progress_callback:
        progress_callback(1.0, "Running deterministic code checks and decision engine...")

    metadata = {
        "model": model_name,
        "batch_size": batch_size,
        "batches": len(batches),
        "reviewer_tool_calls": tool_calls_made,
    }
    return reviewer_by_id, verifier_by_id, errors_by_id, metadata
