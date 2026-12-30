# Contract Redlining Agent

A lightweight Python + Streamlit contract redlining app powered by the Gemini API. No database or login required — all state lives in the Streamlit session.

## Pipeline

1. **Clause splitter (`clause_splitter.py`)** — Deterministic code splits uploaded `.docx`/`.txt` or pasted contract text into numbered clauses.
2. **Reviewer agent (`agents.py`)** — Uses a `get_playbook_rules` function tool to fetch `playbook.json` rules, then returns deviations with rule ID, exact quote, severity, reason, and replacement language.
3. **Verifier agent (`agents.py`)** — Independently challenges every Reviewer finding and also inspects clauses the Reviewer passed.
4. **Deterministic code checks (`checks.py`)** — Verifies every quoted string exists in the clause and compares numeric limits (days, months, Net payment terms) in code.
5. **Decision engine (`decision.py`)** — Ignores model self-rated confidence:
   - `Compliant`: both agents find no issue
   - `Suggest redline`: both agree on a deviation and code checks pass
   - `Escalate`: serious risks (liability, indemnity, data ownership) or payment under Net 30
   - `Human review`: agents disagree, checks fail, ambiguous wording, risky clause with no matching rule, or any API error
   - Also flags playbook topics missing from the contract.

## Setup

1. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
2. Add your API key to `.env`:
   ```env
   GEMINI_API_KEY=your_key_here
   GEMINI_MODEL=gemini-helium
   ```
   When deploying to Streamlit Community Cloud, set `GEMINI_API_KEY` (and optionally `GEMINI_MODEL`) in `.streamlit/secrets.toml`.
3. Run the app:
   ```bash
   streamlit run app.py
   ```

## Notes

- `playbook.json` contains **only** the playbook rules from Track B.
- `sample_contract.txt` contains **only** the sample contract from Track B.
- Evaluation commentary ("What your agent should catch") is never loaded by the app or passed to any prompt.
- For evaluation only — not legal advice.
