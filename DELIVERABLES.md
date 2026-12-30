# Deliverables Checklist

Notes and outline for submitting the Track B Contract Redlining Agent.

## 1. GitHub Repository
- [ ] Confirm `.gitignore` excludes `.env`, `.streamlit/secrets.toml`, and `*.docx`.
- [ ] Verify no API keys or Track B "What your agent should catch" text exist in any committed file.
- [ ] Push code to a GitHub repo (public or invite-only).
- Files included: `app.py`, `agents.py`, `clause_splitter.py`, `checks.py`, `decision.py`, `playbook.json`, `sample_contract.txt`, `requirements.txt`, `README.md`, `BUGLOG.md`, `.gitignore`.

## 2. Live Deployed Link (Streamlit Community Cloud recommended)
- [ ] Connect the GitHub repo on [Streamlit Community Cloud](https://share.streamlit.io).
- [ ] Set main file path to `app.py`.
- [ ] In **App settings → Secrets**, add:
  ```toml
  GEMINI_API_KEY = "your_api_key_here"
  GEMINI_MODEL = "gemini-helium"
  ```
- [ ] Smoke-test the live URL before the interview (load sample → analyze → accept/reject → download report).
- [ ] Note: `gemini-helium` is the default; if it hits temporary `503` spikes, `gemini-3.5-flash` is available as an alternate model in Secrets.

## 3. Short Slide Deck (5–6 Slides Max)
- **Slide 1 — Title & Problem:** Contract Redlining Agent (Zycus Track B). Turns a vendor draft + playbook into clause-by-clause decisions and usable redlines, without blindly trusting the LLM.
- **Slide 2 — Architecture Diagram:**
  `Contract (.docx/.txt/paste)` → **Clause Splitter** (code) → **Reviewer Agent** (`get_playbook_rules` tool, batched) → **Verifier Agent** (challenges findings + checks passed clauses) → **Deterministic Code Checks** (exact quote match + numeric days/months/Net-30 scan) → **Decision Engine** (`Compliant` / `Suggest redline` / `Escalate` / `Human review`) → **Streamlit UI** (Accept/Reject + MD/JSON report).
- **Slide 3 — Product Screenshots:**
  - Load sample contract / summary metrics (`Compliant: 1`, `Suggest redline: 1`, `Escalate: 3`, `Human review: 3`, `Missing topics: 0`).
  - Clause-by-clause side-by-side original vs. proposed redline + decision badges (`C1`, `C2`, `C4`, `C5`).
  - Expandable details showing verified quote checks, numeric checks, and Reviewer vs. Verifier outputs.
  - Downloaded Markdown/JSON report with Accept/Reject logged.
- **Slide 4 — Real Bugs & Debugging (from `BUGLOG.md`):**
  - Pick your strongest story:
    - **Clause 3 duplicate Verifier challenge:** Reviewer returned two `PB-01` findings; flat dict keyed by `rule_id` overwrote the first challenge and printed the second twice → fixed with ordered list + cursor per `rule_id`.
    - **Or `gemini-helium` `503` + `.env` caching:** Valid key hit temporary `503 UNAVAILABLE` and Streamlit cached the pre-edit `agents.py` → added `load_dotenv(override=True)`, exponential backoff retries, and safe fallback to `"Human review"`.
- **Slide 5 — Deliberate Uncertainty vs. Action Design:**
  - Does **not** rely on model self-rated confidence.
  - Acts automatically (`Suggest redline`) **only** when both agents agree **and** code checks pass.
  - Hard-escalates (`Escalate`) serious risks (liability, indemnity, data ownership) and payment `< Net 30`.
  - Routes to `Human review` whenever agents disagree, quotes fail verification, wording is ambiguous, a risky clause has no rule (e.g., `C7` Confidentiality), or an API call fails — never auto-approved.
- **Slide 6 — Limits & Next Steps (optional):**
  - Current run time depends on Gemini availability (`gemini-helium` capacity spikes).
  - Future: export tracked-changes `.docx`, per-clause retry/resume, richer playbook rules (e.g., Confidentiality, consequential damages waiver).
