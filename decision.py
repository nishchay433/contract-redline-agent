"""Deterministic decision engine combining Reviewer, Verifier, and code checks.

Never relies on model self-rated confidence.
"""

from __future__ import annotations

from checks import CheckResult, run_code_checks, scan_clause_for_payment_under_net_30

SERIOUS_RULE_IDS = {"PB-01", "PB-04", "PB-05"}  # Liability, Data Ownership, Indemnification

TOPIC_KEYWORDS: dict[str, tuple[str, ...]] = {
    "PB-01": ("liability", "limitation of liability", "damages", "cap"),
    "PB-02": ("termination for convenience", "terminate for convenience", "convenience"),
    "PB-03": ("auto-renew", "automatically renew", "renewal", "non-renewal"),
    "PB-04": ("data ownership", "all data", "owned by", "derivative works", "customer data"),
    "PB-05": ("indemnif", "hold harmless"),
    "PB-06": ("payment", "invoice", "invoiced", "net 30", "net 15", "pay "),
    "PB-07": ("governing law", "jurisdiction", "courts", "governed by"),
}


def decide_clause(
    clause_text: str,
    reviewer_output: dict | None,
    verifier_output: dict | None,
    playbook_by_id: dict[str, dict],
    api_error: str | None = None,
) -> dict:
    """Compute final decision, rationale, checks, and merged findings for one clause."""
    payment_alert = scan_clause_for_payment_under_net_30(clause_text)

    if api_error:
        return {
            "decision": "Human review",
            "why": f"Agent call failed ({api_error}). Never auto-approved on error.",
            "findings": [],
            "checks": [payment_alert.to_dict()] if payment_alert else [],
            "replacement_text": "",
        }

    if not reviewer_output or not verifier_output:
        return {
            "decision": "Human review",
            "why": "Missing Reviewer or Verifier output; routed to human review.",
            "findings": [],
            "checks": [payment_alert.to_dict()] if payment_alert else [],
            "replacement_text": "",
        }

    rev_findings = reviewer_output.get("findings") or []
    ver_challenges = verifier_output.get("challenges") or []
    ver_missed = verifier_output.get("missed_issues") or []
    ver_ambiguous = bool(verifier_output.get("ambiguous")) or bool(reviewer_output.get("ambiguous"))
    ver_no_rule_risk = bool(verifier_output.get("risky_no_matching_rule")) or bool(
        reviewer_output.get("risky_no_matching_rule")
    )
    ver_status = (verifier_output.get("overall_status") or "").lower()

    all_checks: list[CheckResult] = []
    if payment_alert:
        all_checks.append(payment_alert)

    # Index verifier challenges by (rule_id) as ordered lists so multiple findings
    # sharing a rule_id don't overwrite each other or repeat the same reason twice.
    challenges_by_rule: dict[str, list[dict]] = {}
    for ch in ver_challenges:
        rid = (ch.get("rule_id") or "").strip()
        if rid:
            challenges_by_rule.setdefault(rid, []).append(ch)
    challenge_cursor: dict[str, int] = {}

    # Case 1: Reviewer found no issues
    if not rev_findings:
        if ver_missed or ver_status in ("issue_found", "disagree", "needs_review"):
            extra = "; ".join(
                f"{m.get('rule_id', 'NO_RULE')}: {m.get('reason', '')}" for m in ver_missed
            ) or verifier_output.get("notes", "Verifier identified a potential issue.")
            return {
                "decision": "Human review",
                "why": f"Reviewer passed this clause, but Verifier disagreed: {extra}",
                "findings": ver_missed,
                "checks": [c.to_dict() for c in all_checks],
                "replacement_text": verifier_output.get("suggested_clause_replacement", "") or "",
            }
        if payment_alert and payment_alert.triggered_escalation:
            return {
                "decision": "Escalate",
                "why": f"Deterministic check flagged payment terms under Net 30: {payment_alert.detail}",
                "findings": [],
                "checks": [c.to_dict() for c in all_checks],
                "replacement_text": "",
            }
        if ver_ambiguous:
            return {
                "decision": "Human review",
                "why": "Wording flagged as ambiguous by agent review.",
                "findings": [],
                "checks": [c.to_dict() for c in all_checks],
                "replacement_text": "",
            }
        if ver_no_rule_risk:
            return {
                "decision": "Human review",
                "why": "Clause carries potential risk with no matching playbook rule.",
                "findings": [],
                "checks": [c.to_dict() for c in all_checks],
                "replacement_text": "",
            }
        return {
            "decision": "Compliant",
            "why": "Both Reviewer and Verifier found no deviation from the playbook.",
            "findings": [],
            "checks": [c.to_dict() for c in all_checks],
            "replacement_text": "",
        }

    # Case 2: Reviewer found one or more issues
    agreed_findings: list[dict] = []
    disagreements: list[str] = []
    failed_checks: list[str] = []
    escalation_reasons: list[str] = []

    for f in rev_findings:
        rid = (f.get("rule_id") or "").strip()
        f_checks = run_code_checks(clause_text, f, playbook_by_id)
        all_checks.extend(f_checks)

        quote_ok = all(c.passed for c in f_checks if c.name == "quote_exists")
        if not quote_ok:
            failed_checks.append(f"{rid or 'Unknown'}: quote not found in clause")

        if any(c.triggered_escalation for c in f_checks):
            escalation_reasons.append(f"Payment term under Net 30 ({rid})")

        # Determine verifier agreement for this finding
        ch_list = challenges_by_rule.get(rid, [])
        ch_idx = challenge_cursor.get(rid, 0)
        if ch_idx < len(ch_list):
            ch = ch_list[ch_idx]
            challenge_cursor[rid] = ch_idx + 1
        elif ch_list:
            ch = ch_list[-1]
        elif len(ver_challenges) == 1 and len(rev_findings) == 1:
            ch = ver_challenges[0]
        else:
            ch = None

        if ch is not None:
            verdict = (ch.get("verdict") or "").strip().lower()
            if verdict == "agree":
                agreed_findings.append(f)
                if rid in SERIOUS_RULE_IDS:
                    topic = playbook_by_id.get(rid, {}).get("topic", rid)
                    escalation_reasons.append(f"Serious risk topic: {topic} ({rid})")
                if rid == "PB-06" and "under net 30" in (f.get("reason", "").lower() + " " + (ch.get("reason", "") or "").lower()):
                    escalation_reasons.append("Payment term under Net 30 (PB-06)")
            else:
                msg = f"{rid or 'Finding'}: Verifier verdict '{verdict or 'unclear'}' — {ch.get('reason', '')}"
                if msg not in disagreements:
                    disagreements.append(msg)
        else:
            disagreements.append(f"{rid or 'Finding'}: Verifier did not confirm this finding.")

    # Verifier also caught additional missed issues
    if ver_missed:
        for m in ver_missed:
            disagreements.append(
                f"Verifier caught additional issue ({m.get('rule_id', 'NO_RULE')}): {m.get('reason', '')}"
            )

    if payment_alert and payment_alert.triggered_escalation:
        escalation_reasons.append(payment_alert.detail)

    replacement_text = (
        reviewer_output.get("suggested_clause_replacement")
        or verifier_output.get("suggested_clause_replacement")
        or ""
    ).strip()

    # Priority order:
    # 1. Escalate for confirmed serious risks or payment < Net 30
    if escalation_reasons:
        if failed_checks:
            return {
                "decision": "Human review",
                "why": f"Potential escalation ({'; '.join(dict.fromkeys(escalation_reasons))}), but code checks failed: {'; '.join(failed_checks)}",
                "findings": rev_findings + ver_missed,
                "checks": [c.to_dict() for c in all_checks],
                "replacement_text": replacement_text,
            }
        return {
            "decision": "Escalate",
            "why": "; ".join(dict.fromkeys(escalation_reasons)) + ".",
            "findings": agreed_findings if agreed_findings else rev_findings,
            "checks": [c.to_dict() for c in all_checks],
            "replacement_text": replacement_text,
        }

    # 2. Human review if agents disagree, checks failed, ambiguity, or no matching rule
    if disagreements or failed_checks or ver_ambiguous or ver_no_rule_risk:
        reasons: list[str] = []
        if disagreements:
            reasons.append("Agents disagreed: " + " | ".join(disagreements))
        if failed_checks:
            reasons.append("Code check failed: " + " | ".join(failed_checks))
        if ver_ambiguous:
            reasons.append("Wording flagged as ambiguous.")
        if ver_no_rule_risk:
            reasons.append("Risky clause has no matching playbook rule.")
        return {
            "decision": "Human review",
            "why": " ".join(reasons),
            "findings": rev_findings + ver_missed,
            "checks": [c.to_dict() for c in all_checks],
            "replacement_text": replacement_text,
        }

    # 3. Suggest redline only if both agree and checks pass
    if agreed_findings:
        summary = "; ".join(f"{f.get('rule_id', '')}: {f.get('reason', '')}" for f in agreed_findings)
        return {
            "decision": "Suggest redline",
            "why": f"Both Reviewer and Verifier agree and code checks passed. {summary}",
            "findings": agreed_findings,
            "checks": [c.to_dict() for c in all_checks],
            "replacement_text": replacement_text,
        }

    return {
        "decision": "Human review",
        "why": "Unable to establish clear agreement between Reviewer and Verifier.",
        "findings": rev_findings,
        "checks": [c.to_dict() for c in all_checks],
        "replacement_text": replacement_text,
    }


def find_missing_playbook_topics(
    playbook: dict,
    contract_text: str,
    reviewer_covered_ids: set[str],
    verifier_covered_ids: set[str],
) -> list[dict]:
    """Identify playbook rules whose topics do not appear in the contract."""
    lower = contract_text.lower()
    missing: list[dict] = []
    for rule in playbook.get("rules", []):
        rid = rule["id"]
        if rid in reviewer_covered_ids or rid in verifier_covered_ids:
            continue
        kws = TOPIC_KEYWORDS.get(rid, ())
        if any(k in lower for k in kws):
            continue
        missing.append(
            {
                "id": rid,
                "topic": rule["topic"],
                "rule": rule["rule"],
                "why_it_matters": rule.get("why_it_matters", ""),
            }
        )
    return missing
