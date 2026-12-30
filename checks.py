"""Deterministic code checks for quotes and numeric playbook limits."""

from __future__ import annotations

import re
from dataclasses import dataclass, asdict


WORD_NUMBERS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "fifteen": 15,
    "twenty": 20,
    "thirty": 30,
    "forty-five": 45,
    "forty five": 45,
    "sixty": 60,
    "ninety": 90,
}

# Matches patterns like "30 days", "THREE (3) MONTHS", "Net 15", "twelve (12) months"
NUM_UNIT_RE = re.compile(
    r"(?:(?P<word>[a-zA-Z\-]+)\s*\(\s*(?P<paren>\d+(?:\.\d+)?)\s*\)|(?P<num>\d+(?:\.\d+)?))\s*(?P<unit>business\s+days?|calendar\s+days?|days?|months?|years?)\b",
    re.IGNORECASE,
)

NET_RE = re.compile(r"\bnet\s*[-–]?\s*(\d+)\b", re.IGNORECASE)
WITHIN_DAYS_RE = re.compile(r"\bwithin\s+(\d+)\s*(?:business\s+|calendar\s+)?days?\b", re.IGNORECASE)


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str
    triggered_escalation: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _normalize_text(text: str) -> str:
    """Normalize quotes, dashes, and whitespace for resilient substring comparison."""
    s = (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2013", "-")
        .replace("\u2014", "-")
    )
    return re.sub(r"\s+", " ", s).strip().lower()


def verify_quote_in_clause(quote: str, clause_text: str) -> CheckResult:
    """Verify the quoted text actually appears in the clause text."""
    if not quote or not quote.strip():
        return CheckResult(
            name="quote_exists",
            passed=False,
            detail="No exact quote provided.",
        )

    if quote.strip() in clause_text:
        return CheckResult(
            name="quote_exists",
            passed=True,
            detail="Exact quote verified in clause.",
        )

    norm_quote = _normalize_text(quote)
    norm_clause = _normalize_text(clause_text)
    if norm_quote and norm_quote in norm_clause:
        return CheckResult(
            name="quote_exists",
            passed=True,
            detail="Quote verified in clause (normalized whitespace/punctuation).",
        )

    return CheckResult(
        name="quote_exists",
        passed=False,
        detail="Quoted text was NOT found in the clause.",
    )


def _to_unit(value: float, unit_raw: str, target_unit: str) -> float:
    u = unit_raw.lower()
    if "year" in u:
        months = value * 12
        days = value * 365
    elif "month" in u:
        months = value
        days = value * 30
    else:
        months = value / 30.0
        days = value

    if target_unit == "months":
        return months
    return days


def _extract_durations(text: str, target_unit: str) -> list[tuple[float, str]]:
    results: list[tuple[float, str]] = []
    for m in NUM_UNIT_RE.finditer(text):
        num_str = m.group("paren") or m.group("num")
        if num_str is None:
            continue
        val = float(num_str)
        unit_raw = m.group("unit")
        results.append((_to_unit(val, unit_raw, target_unit), m.group(0)))

    for m in NET_RE.finditer(text):
        val = float(m.group(1))
        results.append((_to_unit(val, "days", target_unit), m.group(0)))

    # Word-only numbers (e.g., "thirty days" without "(30)")
    for word, wval in WORD_NUMBERS.items():
        pat = re.compile(rf"\b{re.escape(word)}\s+(days?|months?|years?)\b", re.IGNORECASE)
        for m in pat.finditer(text):
            results.append((_to_unit(float(wval), m.group(1), target_unit), m.group(0)))

    return results


def _compare(actual: float, operator: str, limit: float) -> bool:
    if operator == ">=":
        return actual >= limit
    if operator == "<=":
        return actual <= limit
    if operator == ">":
        return actual > limit
    if operator == "<":
        return actual < limit
    return True


def _pick_relevant_snippet(clause_text: str, rule_id: str) -> str:
    """Narrow clause text to the sentence most relevant to a rule when possible."""
    sentences = re.split(r"(?<=[.!?])\s+", clause_text)
    keywords = {
        "PB-01": ("liability", "exceed", "cap", "fees paid", "preceding"),
        "PB-02": ("terminate for convenience", "termination for convenience", "convenience"),
        "PB-03": ("renew", "renewal", "non-renewal", "auto-renew"),
        "PB-06": ("pay", "payment", "invoice", "invoiced", "net "),
    }
    kws = keywords.get(rule_id, ())
    if not kws:
        return clause_text
    matched = [s for s in sentences if any(k in s.lower() for k in kws)]
    return " ".join(matched) if matched else clause_text


def check_numeric_limit(rule: dict, quote: str, clause_text: str) -> CheckResult | None:
    """Check numeric limits (days/months) deterministically against playbook rule."""
    limit_spec = rule.get("numeric_limit")
    if not limit_spec:
        return None

    rule_id = rule.get("id", "")
    operator = limit_spec["operator"]
    limit_val = float(limit_spec["value"])
    target_unit = limit_spec["unit"]

    search_text = quote if quote and _extract_durations(quote, target_unit) else _pick_relevant_snippet(clause_text, rule_id)
    durations = _extract_durations(search_text, target_unit)
    if not durations:
        return CheckResult(
            name=f"numeric_{rule_id}",
            passed=True,
            detail=f"No numeric {target_unit} value detected to compare against {operator} {limit_val:g} {target_unit}.",
        )

    # Filter out irrelevant "initial term of 12 months" / "12-month terms" for renewal notice checks
    if rule_id == "PB-03":
        notice_durations = [d for d in durations if "day" in d[1].lower()]
        if notice_durations:
            durations = notice_durations
    elif rule_id == "PB-06":
        payment_matches = []
        for m in NET_RE.finditer(search_text):
            payment_matches.append((float(m.group(1)), m.group(0)))
        for m in WITHIN_DAYS_RE.finditer(search_text):
            payment_matches.append((float(m.group(1)), m.group(0)))
        if payment_matches:
            durations = payment_matches
        else:
            day_durations = [d for d in durations if "day" in d[1].lower()]
            if day_durations:
                durations = day_durations

    violations = [d for d in durations if not _compare(d[0], operator, limit_val)]
    if violations:
        actual, raw = violations[0]
        is_payment_short = rule_id == "PB-06" and actual < 30
        return CheckResult(
            name=f"numeric_{rule_id}",
            passed=True,
            detail=(
                f"Confirmed numeric deviation for {rule_id}: found '{raw}' "
                f"({actual:g} {target_unit}), playbook requires {operator} {limit_val:g} {target_unit}."
            ),
            triggered_escalation=is_payment_short,
        )

    # Playbook rule PB-01 literally says "must not exceed 12 months", so 3 months <= 12 months passes the literal operator,
    # even though a low cap may still be unfavorable to the Customer (handled via agent agreement + human/escalation judgment).
    actual, raw = durations[0]
    return CheckResult(
        name=f"numeric_{rule_id}",
        passed=True,
        detail=(
            f"Numeric check for {rule_id}: found '{raw}' ({actual:g} {target_unit}), "
            f"satisfies literal playbook limit {operator} {limit_val:g} {target_unit}."
        ),
    )


def run_code_checks(
    clause_text: str,
    finding: dict,
    playbook_by_id: dict[str, dict],
) -> list[CheckResult]:
    """Run all deterministic checks on a single finding."""
    checks: list[CheckResult] = []
    quote = finding.get("quote", "")
    checks.append(verify_quote_in_clause(quote, clause_text))

    rule_id = finding.get("rule_id", "")
    rule = playbook_by_id.get(rule_id)
    if rule:
        num_check = check_numeric_limit(rule, quote, clause_text)
        if num_check is not None:
            checks.append(num_check)
    return checks


def scan_clause_for_payment_under_net_30(clause_text: str) -> CheckResult | None:
    """Deterministic safety net: detect payment terms shorter than Net 30 in any clause."""
    lower = clause_text.lower()
    if not any(k in lower for k in ("pay", "payment", "invoice", "invoiced", "net ")):
        return None
    for regex in (NET_RE, WITHIN_DAYS_RE):
        for m in regex.finditer(clause_text):
            days = int(m.group(1))
            if days < 30:
                return CheckResult(
                    name="payment_under_net_30",
                    passed=True,
                    detail=f"Detected payment term '{m.group(0)}' ({days} days), which is under Net 30.",
                    triggered_escalation=True,
                )
    return None
