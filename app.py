"""Streamlit UI for the Contract Redlining Agent."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import streamlit as st

from agents import DEFAULT_BATCH_SIZE, analyze_clauses, get_config, load_playbook
from clause_splitter import extract_text_from_docx_bytes, split_contract_into_clauses
from decision import decide_clause, find_missing_playbook_topics

BASE_DIR = Path(__file__).parent
PLAYBOOK_PATH = BASE_DIR / "playbook.json"
SAMPLE_CONTRACT_PATH = BASE_DIR / "sample_contract.txt"

DECISION_STYLES = {
    "Compliant": ("✅", "#1b7a3d", "#e8f5ec"),
    "Suggest redline": ("✏️", "#9a6700", "#fff8dc"),
    "Escalate": ("🚨", "#b42318", "#fef3f2"),
    "Human review": ("👀", "#1d4ed8", "#eff6ff"),
}

st.set_page_config(page_title="Contract Redlining Agent", page_icon="📄", layout="wide")


def _init_state() -> None:
    st.session_state.setdefault("contract_text", "")
    st.session_state.setdefault("contract_name", "")
    st.session_state.setdefault("results", None)
    st.session_state.setdefault("actions", {})


def _build_markdown_report(results: dict, actions: dict[str, str]) -> str:
    lines = [
        "# Contract Redlining Report",
        "",
        f"- **Contract:** {results.get('contract_name', 'Untitled')}",
        f"- **Generated:** {results.get('timestamp', '')}",
        f"- **Model:** `{results.get('meta', {}).get('model', '')}`",
        f"- **Reviewer `get_playbook_rules` tool calls:** {results.get('meta', {}).get('reviewer_tool_calls', 0)}",
        "",
        "## Summary",
    ]
    counts = results.get("counts", {})
    for k in ("Compliant", "Suggest redline", "Escalate", "Human review"):
        lines.append(f"- **{k}:** {counts.get(k, 0)}")

    missing = results.get("missing_topics", [])
    lines.append("")
    lines.append("## Missing Playbook Topics")
    if missing:
        for m in missing:
            lines.append(f"- **{m['id']} — {m['topic']}:** {m['rule']}")
    else:
        lines.append("- None detected.")

    lines.append("")
    lines.append("## Clause-by-Clause Review")
    for item in results.get("clauses", []):
        cid = item["clause_id"]
        user_action = actions.get(cid, "Pending")
        lines.extend(
            [
                "",
                f"### {item['heading']} (`{cid}`)",
                f"- **Decision:** {item['decision']}",
                f"- **User Action:** {user_action}",
                f"- **Why:** {item['why']}",
                "",
                "**Original:**",
                f"> {item['original_text']}",
                "",
            ]
        )
        if item.get("replacement_text"):
            lines.extend(["**Proposed Redline:**", f"> {item['replacement_text']}", ""])

        findings = item.get("findings", [])
        if findings:
            lines.append("**Findings:**")
            for f in findings:
                lines.append(
                    f"- `{f.get('rule_id', '')}` ({f.get('severity', '')}): {f.get('reason', '')} "
                    f"| Quote: `\"{f.get('quote', '')}\"` | Replacement: `\"{f.get('replacement_language', '')}\"`"
                )
            lines.append("")

        checks = item.get("checks", [])
        if checks:
            lines.append("**Code Checks:**")
            for ch in checks:
                status = "PASS" if ch.get("passed") else "FAIL"
                lines.append(f"- [{status}] `{ch.get('name')}`: {ch.get('detail')}")

    return "\n".join(lines).strip() + "\n"


def _render_badge(decision: str) -> str:
    icon, fg, bg = DECISION_STYLES.get(decision, ("•", "#333333", "#eeeeee"))
    return (
        f'<span style="display:inline-block;padding:3px 10px;border-radius:999px;'
        f'background:{bg};color:{fg};font-weight:600;font-size:0.85rem;">'
        f"{icon} {decision}</span>"
    )


def main() -> None:
    _init_state()
    playbook = load_playbook(PLAYBOOK_PATH)
    playbook_by_id = {r["id"]: r for r in playbook.get("rules", [])}
    api_key, model_name = get_config()

    st.title("Contract Redlining Agent")
    st.caption(
        "Dual-agent pipeline (Reviewer with `get_playbook_rules` tool → Independent Verifier → "
        "Deterministic quote & numeric checks → Rule-based decision engine)."
    )

    with st.sidebar:
        st.header("Configuration")
        st.write(f"**Model:** `{model_name}`")
        if api_key:
            st.success("GEMINI_API_KEY configured")
        else:
            st.warning("GEMINI_API_KEY missing — add it to `.env` or Streamlit secrets.")

        batch_size = st.slider("Clauses per batch", min_value=1, max_value=8, value=DEFAULT_BATCH_SIZE)

        st.divider()
        st.subheader(f"Playbook ({len(playbook.get('rules', []))} rules)")
        for r in playbook.get("rules", []):
            tag = " *(serious)*" if r.get("serious") else ""
            st.markdown(f"- **{r['id']}** — {r['topic']}{tag}")

        st.divider()
        st.caption(
            "For evaluation only — not legal advice. Session state only (no database or login)."
        )

    # Input section
    st.subheader("1. Load Contract")
    in_col1, in_col2 = st.columns([2, 1])
    with in_col1:
        uploaded = st.file_uploader("Upload a `.docx` or `.txt` contract", type=["docx", "txt"])
    with in_col2:
        st.write("")
        st.write("")
        if st.button("Load sample contract", use_container_width=True):
            st.session_state["contract_text"] = SAMPLE_CONTRACT_PATH.read_text(encoding="utf-8")
            st.session_state["contract_name"] = "sample_contract.txt"
            st.session_state["results"] = None
            st.session_state["actions"] = {}
            st.rerun()

    if uploaded is not None:
        raw = uploaded.read()
        if uploaded.name.lower().endswith(".docx"):
            text = extract_text_from_docx_bytes(raw)
        else:
            text = raw.decode("utf-8", errors="replace")
        if uploaded.name != st.session_state.get("contract_name"):
            st.session_state["contract_text"] = text
            st.session_state["contract_name"] = uploaded.name
            st.session_state["results"] = None
            st.session_state["actions"] = {}

    contract_text = st.text_area(
        "Or paste contract text below",
        value=st.session_state["contract_text"],
        height=200,
        placeholder="Paste contract text here, upload a file, or click 'Load sample contract'.",
    )
    if contract_text != st.session_state["contract_text"]:
        st.session_state["contract_text"] = contract_text
        if not st.session_state["contract_name"]:
            st.session_state["contract_name"] = "pasted_contract.txt"

    run_btn = st.button(
        "Analyze & Redline Contract",
        type="primary",
        disabled=not contract_text.strip(),
    )

    if run_btn:
        clauses = split_contract_into_clauses(contract_text)
        if not clauses:
            st.error("No clauses could be extracted from the contract text.")
        elif not api_key:
            st.error("GEMINI_API_KEY is not set. Add it to `.env` (or Streamlit secrets) and restart.")
        else:
            progress_bar = st.progress(0.0, text="Starting analysis...")

            def on_progress(pct: float, msg: str) -> None:
                progress_bar.progress(min(1.0, max(0.0, pct)), text=msg)

            reviewer_by_id, verifier_by_id, errors_by_id, meta = analyze_clauses(
                clauses=clauses,
                playbook=playbook,
                api_key=api_key,
                model_name=model_name,
                batch_size=batch_size,
                progress_callback=on_progress,
            )
            progress_bar.empty()

            clause_results = []
            counts = {"Compliant": 0, "Suggest redline": 0, "Escalate": 0, "Human review": 0}
            rev_covered: set[str] = set()
            ver_covered: set[str] = set()

            for c in clauses:
                if c.is_preamble:
                    continue
                rev_out = reviewer_by_id.get(c.id)
                ver_out = verifier_by_id.get(c.id)
                if rev_out:
                    rev_covered.update(rev_out.get("covered_rule_ids") or [])
                    for f in rev_out.get("findings") or []:
                        if f.get("rule_id"):
                            rev_covered.add(f["rule_id"])
                if ver_out:
                    ver_covered.update(ver_out.get("covered_rule_ids") or [])

                decision_out = decide_clause(
                    clause_text=c.text,
                    reviewer_output=rev_out,
                    verifier_output=ver_out,
                    playbook_by_id=playbook_by_id,
                    api_error=errors_by_id.get(c.id),
                )
                counts[decision_out["decision"]] = counts.get(decision_out["decision"], 0) + 1
                clause_results.append(
                    {
                        "clause_id": c.id,
                        "heading": c.heading,
                        "original_text": c.text,
                        "decision": decision_out["decision"],
                        "why": decision_out["why"],
                        "replacement_text": decision_out["replacement_text"],
                        "findings": decision_out["findings"],
                        "checks": decision_out["checks"],
                        "reviewer_output": rev_out,
                        "verifier_output": ver_out,
                        "error": errors_by_id.get(c.id),
                    }
                )

            missing_topics = find_missing_playbook_topics(
                playbook=playbook,
                contract_text=contract_text,
                reviewer_covered_ids=rev_covered,
                verifier_covered_ids=ver_covered,
            )

            st.session_state["results"] = {
                "contract_name": st.session_state["contract_name"] or "contract.txt",
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "meta": meta,
                "counts": counts,
                "missing_topics": missing_topics,
                "clauses": clause_results,
            }
            st.session_state["actions"] = {}

    results = st.session_state.get("results")
    if not results:
        return

    st.divider()
    st.subheader("2. Review Summary")
    counts = results["counts"]
    missing = results["missing_topics"]

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("Compliant", counts.get("Compliant", 0))
    m2.metric("Suggest redline", counts.get("Suggest redline", 0))
    m3.metric("Escalate", counts.get("Escalate", 0))
    m4.metric("Human review", counts.get("Human review", 0))
    m5.metric("Missing topics", len(missing))

    if missing:
        st.warning(
            "**Playbook topics missing from this contract:**\n"
            + "\n".join(f"- **{m['id']} — {m['topic']}**: {m['rule']}" for m in missing)
        )

    # Download controls
    d1, d2, _ = st.columns([2, 2, 1])
    md_report = _build_markdown_report(results, st.session_state["actions"])
    json_payload = json.dumps(
        {**results, "user_actions": st.session_state["actions"]},
        indent=2,
    )
    with d1:
        st.download_button(
            "Download Markdown report",
            data=md_report,
            file_name="redline_report.md",
            mime="text/markdown",
            use_container_width=True,
        )
    with d2:
        st.download_button(
            "Download JSON report",
            data=json_payload,
            file_name="redline_report.json",
            mime="application/json",
            use_container_width=True,
        )

    st.subheader("3. Clause-by-Clause Redlines")
    for item in results["clauses"]:
        cid = item["clause_id"]
        action = st.session_state["actions"].get(cid, "Pending")
        with st.container(border=True):
            top_left, top_right = st.columns([3, 1])
            with top_left:
                st.markdown(
                    f"**{item['heading']}** (`{cid}`) &nbsp; {_render_badge(item['decision'])}",
                    unsafe_allow_html=True,
                )
            with top_right:
                st.markdown(f"<div style='text-align:right;font-size:0.85rem;'>Action: <b>{action}</b></div>", unsafe_allow_html=True)

            st.markdown(f"**Why:** {item['why']}")

            c_orig, c_red = st.columns(2)
            with c_orig:
                st.caption("Original clause")
                st.write(item["original_text"])
            with c_red:
                st.caption("Proposed redline")
                if item.get("replacement_text"):
                    st.write(item["replacement_text"])
                else:
                    st.info("No redline proposed.")

            b1, b2, _ = st.columns([1, 1, 4])
            with b1:
                if st.button("Accept", key=f"accept_{cid}", use_container_width=True):
                    st.session_state["actions"][cid] = "Accepted"
                    st.rerun()
            with b2:
                if st.button("Reject", key=f"reject_{cid}", use_container_width=True):
                    st.session_state["actions"][cid] = "Rejected"
                    st.rerun()

            with st.expander("Details (findings, code checks, agent outputs)"):
                if item.get("findings"):
                    st.markdown("**Findings**")
                    st.json(item["findings"])
                if item.get("checks"):
                    st.markdown("**Deterministic Code Checks**")
                    st.json(item["checks"])
                if item.get("reviewer_output"):
                    st.markdown("**Reviewer Output**")
                    st.json(item["reviewer_output"])
                if item.get("verifier_output"):
                    st.markdown("**Verifier Output**")
                    st.json(item["verifier_output"])
                if item.get("error"):
                    st.error(item["error"])


if __name__ == "__main__":
    main()
