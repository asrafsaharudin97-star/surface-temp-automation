# AGENTS.md — Engineering Guardrails

Follow these rules strictly in every session on `surface-temp-automation`:

1. **Always Read `CODEMAP.md` First**
   - Before inspecting or editing code, read `CODEMAP.md` to locate the exact target files.
   - Avoid scanning unrelated files to conserve tokens and context.

2. **Anti-Regression & Minimal Diff**
   - Make surgical, minimal changes only to the files required for the task.
   - Never break existing mandatory safety interlocks:
     - `Component Burn`
     - `TC Open`
     - `TC Detached` auto-abort
     - `EMERGENCY STOP (TESTER)`
   - Preserve default datalogger port `34318`, Excel-free reporting (no Pass/Fail labels), and rolling GUI caps.

3. **No Bloated Code**
   - Keep functions short, modular, and readable.
   - Do not rewrite working files, introduce unnecessary abstractions, or write overly long code when a clean minimal fix works.

4. **Keep `CODEMAP.md` Updated**
   - Update `CODEMAP.md` whenever major structural, architectural, data-flow, or new class/module changes are made.
   - Skip updating `CODEMAP.md` for minor or localized bug fixes.

5. **Mandatory Verification**
   - After any code change, run `python -m unittest discover -s tests -v` and confirm all tests pass before finishing.
