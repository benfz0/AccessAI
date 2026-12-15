# AccessAI Agent Guidance

Read `.agents-cli-spec.md` first before making changes in any step (Steps 1–7).

## Non-Negotiable Project Rules
- Keep development, execution, testing, and demonstrations strictly local.
- Only official Google development tools and SDKs (`google-adk` and its required dependencies) may be installed, and only in the project-local `.venv`.
- Prefer the Python standard library (`sqlite3`, `math`, `dataclasses`, `enum`, `datetime`, `json`, `argparse`, `unittest`). Make no global configuration changes.
- Mention optional non-Google tools only if relevant; never install them or ask to install them.
- Never request credentials, authenticate externally, invoke cloud APIs, enable services, provision resources, deploy, or push to Git.
- Keep Gemini integration prepared in `app/agent.py` (`access_ai_agent`) and disabled by default (`ACCESSAI_ENABLE_GEMINI=false`). Never represent scripted offline output as live Gemini agent activity.
- Preserve a simple single-agent ADK v2 architecture (`access_ai_agent` + 6 ordinary Python function tools; no sub-agents, ambient processes, or elaborate workflow graphs).

## Local Commands
- Seed local fictional SQLite databases: `uv run --no-sync python -m app.db_cli seed`
- Reset all local SQLite databases: `uv run --no-sync python -m app.db_cli reset`
- Toggle a simulated disruption: `uv run --no-sync python -m app.db_cli disrupt disr_bay_elevator_outage --active`
- Run offline 4-turn direct-tool demo: `uv run --no-sync python -m app.demo`
- Run offline test suite: `uv run --no-sync python -m unittest discover -s tests -v`
- Inspect project & skills: `agents-cli info`
