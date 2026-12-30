# Bug Log

Real errors encountered while building and running this project, and how they were fixed.

## 1. `python.exe` WindowsApps alias failed inside shell
- **Symptom:** Running `python --version` returned `Program 'python.exe' failed to run: The file cannot be accessed by the system`.
- **Cause:** `where.exe python` resolved to the Microsoft Store stub at `C:\Users\zycus\AppData\Local\Microsoft\WindowsApps\python.exe` ahead of the real Python 3.14 install.
- **Fix:** Invoked the real interpreter directly at `C:\Users\zycus\AppData\Local\Python\pythoncore-3.14-64\python.exe`.

## 2. `pip install` failed to reach PyPI inside default sandbox
- **Symptom:** Installing `google-genai` and `python-dotenv` failed with `NameResolutionError: Failed to resolve 'pypi.org'`.
- **Cause:** Standard command sandbox disables outbound network access.
- **Fix:** Re-ran `pip install google-genai python-dotenv` outside the sandbox; installed `google-genai 3.12.0` and `python-dotenv 1.2.5`.

## 3. `verify_app.py` failed to import local modules from scratch directory
- **Symptom:** `ModuleNotFoundError: No module named 'clause_splitter'`.
- **Cause:** Running a script stored outside the workspace root does not place the workspace directory on `sys.path`.
- **Fix:** Inserted `os.getcwd()` onto `sys.path` at the top of the verification script.

## 4. `gemini-helium` returned temporary `503 UNAVAILABLE`
- **Symptom:** Live connectivity check confirmed `GEMINI_API_KEY` is valid and `models/gemini-helium` exists, but returned `503 UNAVAILABLE: This model is currently experiencing high demand`.
- **Cause:** Temporary server-side capacity spike on `gemini-helium`.
- **Fix:** Already covered by exponential backoff retry in `agents.py` (3 attempts) and safe fallback to `"Human review"` on failure. Also updated `get_config()` to call `load_dotenv(override=True)` so changing `GEMINI_MODEL` or `GEMINI_API_KEY` in `.env` takes effect on rerun without restarting Streamlit.

## 5. Duplicate Verifier challenge text when two findings share `rule_id` (`C3`)
- **Symptom:** On Clause 3 (Limitation of Liability), the Reviewer emitted two `PB-01` findings and the `Why` line repeated the same Verifier `'uncertain'` challenge twice.
- **Cause:** `decision.py` indexed Verifier challenges in a flat dict keyed by `rule_id`, overwriting the first challenge with the second and reusing it for both findings.
- **Fix:** Changed challenge lookup in `decision.py` to an ordered list per `rule_id` with a cursor and deduplicated `disagreements`.

## 6. Long wait times when `gemini-helium` hits `503` spikes
- **Symptom:** During a high-demand spike on `gemini-helium`, the 8-clause sample run could wait 2–3+ minutes across retries.
- **Cause:** Default SDK timeout + 3 retries across sequential Reviewer/Verifier batches multiplied server-side wait times.
- **Fix:** Added explicit `HttpOptions(timeout=45_000)` (45s per request) and reduced `MAX_RETRIES` from 3 to 2 so overloaded calls fail fast into `"Human review"` instead of hanging indefinitely.

## 7. `gemini-2.5-flash` returned `404 NOT_FOUND` on this API key
- **Symptom:** Live latency check showed `gemini-2.5-flash` is unavailable to new users (`404 NOT_FOUND`), while `gemini-helium` returned `503 UNAVAILABLE` and `gemini-3.5-flash` succeeded in `4.58s`.
- **Fix:** Tested `GEMINI_MODEL=gemini-3.5-flash` in the UI, which ran slightly slower than `gemini-helium` on full contract runs, so reverted `.env` back to `GEMINI_MODEL=gemini-helium` (keeping model configurable via `.env` / Streamlit secrets).

## 8. `504 DEADLINE_EXCEEDED` on Streamlit Cloud with 45s timeout
- **Symptom:** Live deployed app routed all 8 clauses to `Human review` with `504 DEADLINE_EXCEEDED: Deadline expired before operation could complete.`
- **Cause:** `HttpOptions(timeout=45_000)` was too tight for a full 4-clause `gemini-helium` batch, and `_is_rate_limit_or_transient()` didn't retry `504` / `deadline_exceeded`.
- **Fix:** Increased `REQUEST_TIMEOUT_MS` to `90_000` (90s) and added `"504"` and `"deadline_exceeded"` to the transient retry list in `agents.py`.

## 9. `gemini-helium` free-tier daily quota is 20 requests/day
- **Symptom:** `429 RESOURCE_EXHAUSTED` — `Generate content requests per day limit exceeded on Free Tier (limit: 20, model: gemini-helium)`.
- **Cause:** Repeated local + deployed tests hit the 20 RPD free-tier cap for `gemini-helium` (quota is tracked per model). Safe fallback worked as designed: all clauses routed to `Human review` ("Never auto-approved on error").
- **Fix/Mitigation:** Switch `GEMINI_MODEL` in Streamlit Secrets / `.env` to `gemini-3.5-flash` (separate quota bucket) for additional testing today, and use **Clauses per batch = `8`** for the sample contract to cut calls from ~6 down to ~3 per run.
