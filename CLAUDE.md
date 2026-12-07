# Project Context & Agent Instructions (Personal AI Workforce v16)

## 1. User Language & Communication Profile (Mandatory)
- **Primary Language:** Burmese (မြန်မာစာ) — ရိုးရှင်းနားလည်လွယ်အောင် ရှင်းပြရမည်။
- **Academic / CS Terms:** Traditional Chinese (`繁體中文`, TOCFL B1) တွဲဖော်ပြရမည် (ဥပမာ — Derivative `導數`, Matrix `矩陣`, Integration `積分`, Algorithm `演算法`, Vector Database `向量資料庫`)။
- **English Level:** Basic — Coding/Tech keyword များကို မြန်မာလို အမြဲတွဲရှင်းပြရမည်။

## 2. Tech Stack & Storage Architecture
- **Languages & Frameworks:** Python 3.11+, FastAPI, Docker, httpx, Bash
- **Memory & RAG:** JSON Long-Term Memory + `InMemoryCosineVectorStore` + parallel `deep_research` (multi-source cited synthesis); optional PostgreSQL + `pgvector` interface in `harness/memory/vector_store.py`.
- **CLI Agents Supported:** OpenCode (`opencode`), Claude (`claude`), Qwen (`qwen`), Antigravity (`agy`)
- **PRD Workflow:** `docs/PRDs/active/` & `docs/PRDs/active/phases/` using `skills/create-prd/feature-template.md`
- **Testing:** `python3 -m unittest discover -s tests -v`

## 3. Hard Safety Rules
- **Assistant AI Clarification Rule (首席幕僚需求澄清規則):** Assistant AI သည် UI/Frontend တစ်ခုတည်းအတွက် မဟုတ်ဘဲ မည်သည့် Task (Bug Fix, Backend/API, Automation, Research, DevOps, General, UI/Frontend) မဆို CEO ၏ ဆိုလိုရင်းနှင့် လိုအပ်ချက်ကို မေးခွန်းတို ၂–၃ ခု အရင်မေးမြန်းအတည်ပြုပြီးမှ Directive ရေး၍ CEO Approve တောင်းရမည်။
- **Gatekeeper & Tamper Check:** CEO Approval မပါဘဲ သို့မဟုတ် Approve ပြီးနောက် Directive ပြောင်းသွားပါက Manager AI မလုပ်ဆောင်ရ။
- **Mandatory TDD Iron Law (測試驅動開發鐵律):** Production code မရေးမီ failing test (RED) ကို အရင်ရေးပြီး `pytest_runner` (သို့) `mcp__workforce__run_tdd_tests` ဖြင့် fail ဖြစ်ကြောင်း အတည်ပြုရမည်။ ထို့နောက် minimal code ရေး၍ GREEN ဖြစ်အောင်လုပ်ပြီးမှ Refactor လုပ်ရမည် (`skills/tdd-workflow/SKILL.md`)။
- **Execution Isolation:** Production code execution တွင် `docker_python_runner` (`--network=none --read-only --cap-drop=ALL --pids-limit=64`) ကိုသာ သုံးပါ။
- **Path Containment & Secret Redaction:** File tools များသည် `allowed_root` အတွင်းသာ ဖတ်ရမည်။ Audit log များတွင် Secret များကို Redact လုပ်ရမည်။

## 4. Sub-Agent Model Policy (Mandatory — 分層預算模型)
- **Tier 1 (Assistant AI, Manager AI):** Premium reasoning model (configured in `config/model_tiers.yaml`).
- **Tier 2 (Staff Agents):** Budget high-speed model (configured in `config/model_tiers.yaml`).

## 5. Personal Guardrail Standard (PGS v1 — 個人護欄標準)
- **Phase 0 Skills:** ပရောဂျက်/Feature အသစ်တိုင်း မစမီ `skills/pre-flight-checklist/SKILL.md` နှင့် `skills/project-charter/SKILL.md` ကို သုံးပါ။
- **Phase 0 Gate (မဖြစ်မနေ စစ်ဆေးရန်):** ကုဒ်မရေးမီ `PERSONAL_PROFILE.yaml` ကို `python3 guardrail_gate.py` ဖြင့် စစ်ဆေးရမည်။ Guardrail မပြည့်စုံလျှင် ကုဒ် မရေးရ။
- **1. Context Switching (အာရုံပြောင်းလဲမှု):** `wip_limit = 1` — Active project တစ်ခုတည်းကိုသာ လုပ်ပါ။
- **2. DIY Tendency (ကိုယ်တိုင်အကုန်လုပ်ချင်စိတ်):** Task တိုင်းကို `DIY` / `BUY` / `AGENT` / `DELEGATE` tag တပ်ပြီး မေးခွန်း ၃ ခု စစ်ပါ။
- **3. Perfectionism (အပြစ်ကင်းစင်လိုစိတ်):** `time_box_hours = 2` နှင့် `definition_of_done` ကို လိုက်နာပါ။
- **4. Legacy Habits (အကျင့်ဟောင်းများ):** Ruff / Mypy / Bandit linter စည်းမျဉ်းများ (`git-cli-rule.md`) ကို လိုက်နာပါ။
- **5. Shiny Object (အသစ်မြင်တိုင်း စမ်းချင်စိတ်):** စိတ်ကူးအသစ်များကို `ideas/parking_lot.md` ထဲတွင် ၇ ရက် (`cooldown_days = 7`) သိမ်းထားပါ。
