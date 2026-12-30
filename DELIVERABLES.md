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

## 4. Interview Cheat Sheet (Live Demo & Talking Points)
- **Live URL:** `https://contract-redline-agent-bycysx39nmwzm9xfkdqf3x.streamlit.app`
- **GitHub Repo:** `https://github.com/nishchay433/contract-redline-agent`
- **Best settings during the interview:**
  - **Batch size `4`** is balanced; drop to **`2` or `3`** if you ever see `504 DEADLINE_EXCEEDED` (lighter calls finish faster). Raise to **`8`** if you want fewer total API calls (6 → 3) on the free tier.
  - **Default model:** `gemini-helium` (configured in Streamlit Secrets). **Do NOT switch to `gemini-2.5-flash`** (returns `404 NOT_FOUND` on new keys). Backup option if `gemini-helium` spikes with `503`: `gemini-3.5-flash` (verified working).
  - Don't run back-to-back full contracts in the same minute on the free tier; warm up once before the slot.
- **30-second pitch:** "We split the contract in code, run a Reviewer agent that calls `get_playbook_rules`, run an independent Verifier that challenges findings *and* checks passed clauses, run deterministic quote + numeric checks in Python, and feed everything into a rule-based decision engine that never trusts self-rated AI confidence."
- **Best debugging story to tell:** Deployed app hit `504 DEADLINE_EXCEEDED` because our 45s timeout cut off 4-clause `gemini-helium` batches and our retry logic only caught `503`/`429`. Crucially, our safety fallback worked — all 8 clauses went to `Human review` instead of being falsely approved. Fixed by raising timeout to `90s` and retrying `504` / `deadline_exceeded`. (Backup story: Clause 3 duplicate Verifier challenge fix when two `PB-01` findings shared a `rule_id`.)
- **Deliberate uncertainty vs. action choice:** Only auto-suggest redlines when **both** agents agree **and** code checks pass; hard-escalate serious risks (liability, indemnity, data ownership, payment `< Net 30`); route disagreements, failed quote checks, ambiguity, no-rule risks (e.g., Confidentiality), and any API error to `Human review`.
- **Keep clean:** Never mention or show the Track B *"What your agent should catch"* section inside prompts or app code — verified absent via automated leak check.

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
