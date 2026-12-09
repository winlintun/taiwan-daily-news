# Personal AI Workforce Blueprint (v16 — Hardened Production-Grade)

4-Tier AI Workforce (`CEO → Assistant AI → Manager AI → Staff AI`) with:
- **Multi-Agent CLI Launcher** (`main.py` + `launcher.py`) for OpenCode / Claude / Qwen / Agy
- **Dynamic YAML Tiered LLM Client** (`llm/client.py`): Anthropic Messages API, Gemini (`x-goog-api-key` header), Groq, OpenAI, Ollama, `httpx` + retry/backoff (429/5xx)
- **Hardened Docker Sandbox** (`--cap-drop=ALL`, `--tmpfs /tmp:size=16m,noexec`, `--name` + `docker kill` on timeout)
- **AST Code Review** (`tools/code_review_tool.py`) + Bandit in CI
- **Full Async Quality Gate** (`ManagerAI.run_workflow_async`) with Planner, STM, Tracer & Circuit Breaker
- **VectorMemory Protocol** (`harness/memory/vector_store.py`) + **Localhost/Token-Protected Observability Dashboard** (`api/dashboard.py`)

## Quick Start
```bash
cp .env.example .env
python3 main.py                                  # Interactive CLI Launcher
python3 demo.py                                  # Offline Workflow Demo
python3 -m unittest discover -s tests -v         # Run All Unit Tests
python3 guardrail_gate.py                        # Phase 0 PGS v1 Guardrail Check
python3 api/dashboard.py                         # Dashboard (127.0.0.1:8080)
python3 main.py --bootstrap ./new-project        # PGS check -> PRD + project_book/
python3 main.py --memory-read "Stripe timeout"   # Preferences + episodes + vector hits
python3 main.py --memory-write "Topic" "Summary" --approve
python3 main.py --research "query"               # Multi-source cited research
python3 main.py --workspace /path/to/project --memory-read "query"
```

Memory episodes are persisted in `memory_store/long_term/` with a JSON vector index;
external `--workspace` runs isolate their state under `workspaces/<slug>/`. The Manager
writes a memory episode, an artifact record, and a `project_book/` status entry after each
successful workflow, and reads prior episodes at the start of the next workflow.
Runtime state — memory `*.json`/`*.lock` files, logs, and CLI tooling state such as
`.qoder/` — stays local and is excluded via `.gitignore`.

## Personal Guardrail Standard (PGS v1 — 個人護欄標準)
- **Core Rule:** `PERSONAL_PROFILE.yaml` မဖြည့်ဘဲ / `guardrail_gate.check()` မအောင်မြင်ဘဲ ကုဒ်အသစ် မရေးရပါ။
- **5 Habit Guardrails:** WIP Limit = 1, Task Tagging (`DIY/BUY/AGENT/DELEGATE`), Time-box 2h + DoD, Code Style/Linter, Shiny Object 7-day Cooldown (`ideas/parking_lot.md`).

## Taiwan Daily Reading (Ubuntu Docker Dev + PostgreSQL + Manual Ollama)
```bash
docker compose up -d --build                                              # Start website container (127.0.0.1:8000, hy-mt auto disabled)
TAIWAN_DAILY_PORT=8080 docker compose up -d --build                       # Override host port if 8000 is already allocated
curl http://127.0.0.1:8000/health                                         # Health check
.venv/bin/python scripts/translate_news_ollama.py --timeout 180 --retries 2 --cooldown 0.5  # Manually translate latest 10 news via local Ollama -> PostgreSQL + SQLite backup
```
Expose securely via **Cloudflare Tunnel → Add Route** pointing to `http://127.0.0.1:8000` (or `http://127.0.0.1:${TAIWAN_DAILY_PORT}`). Full details in [taiwan_daily/README.md](taiwan_daily/README.md).
