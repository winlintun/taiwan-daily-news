# GitHub CI Workflow & Blueprint Script Rules (`git-cli-rule.md`)

> **ရည်ရွယ်ချက် (`目的`):**
> `create_personal_agent_blueprint-*.py` နှင့် ထုတ်ပေးသော Project File များအားလုံးသည် `.github/workflows/ci.yml` (GitHub CI Workflow — `持續整合工作流程`) တွင် **Error (`錯誤`) လုံးဝမရှိဘဲ** အမြဲ Pass ဖြစ်စေရန် ဤစည်းမျဉ်းများကို မဖြစ်မနေ လိုက်နာရမည်။

---

## 1. Ruff Linter Rules (`程式碼檢查規則`)
`pyproject.toml` တွင် `target-version = "py311"` နှင့် `line-length = 100` သတ်မှတ်ထားသောကြောင့်-

1. **UTC Timezone (`UP017`):**
   - ❌ မသုံးရ: `from datetime import datetime, timezone` နှင့် `datetime.now(timezone.utc)`
   - ✅ သုံးရမည်: `from datetime import UTC, datetime` နှင့် `datetime.now(UTC)`
2. **Import Sorting (`I001`):**
   - Standard library, third-party, local import များကို အက္ခရာစဉ် (`alphabetical order`) အတိုင်း စီရမည်။
3. **Cache Decorator (`UP033`):**
   - ❌ မသုံးရ: `@functools.lru_cache(maxsize=None)`
   - ✅ သုံးရမည်: `@functools.cache`
4. **No Unused Variables (`F841`):**
   - အသုံးမပြုသော local variable များ မထားရ။ Return value မလိုလျှင် တိုက်ရိုက်ခေါ်ပါ။
5. **Executable Shebang (`EXE001`):**
   - ဖိုင်ထိပ်တွင် `#!/usr/bin/env python3` ပါလျှင် `chmod +x <file>.py` ဖြင့် executable bit (`可執行權限`) အမြဲပေးရမည်။

---

## 2. Mypy Static Type Checking Rules (`靜態型別檢查規則`)
`pyproject.toml` တွင် `ignore_missing_imports = true` နှင့် `warn_unused_ignores = true` ဖွင့်ထားသောကြောင့်-

1. **No Redundant `# type: ignore` (`unused-ignore`):**
   - Optional import များ (`yaml`, `httpx`, `fastapi`, `uvicorn`, `google.genai`) ပေါ်တွင် `# type: ignore[import-untyped]` သို့မဟုတ် `# type: ignore[import-not-found]` **မရေးရ** (`ignore_missing_imports = true` က အလိုအလျောက် ကိုင်တွယ်ပြီးသားဖြစ်သည်)။
2. **Guard Optional Strings (`union-attr`):**
   - `str | None` ဖြစ်နိုင်သော expression များကို `.strip()` / `.lower()` မခေါ်မီ `or ""` ဖြင့် `str` ဖြစ်ကြောင်း သေချာစေရမည်။
   - ဥပမာ: `pref = (preferred_agent or os.getenv("DEFAULT_AGENT") or "").strip().lower()`
3. **Explicit Collection Types (`arg-type` / `return-value`):**
   - `list.sort(key=...)` သုံးမည့် list များကို `scored: list[dict[str, Any]] = []` ကဲ့သို့ Type Annotation (`型別註解`) တိတိကျကျ ပေးရမည်။
4. **No Untyped Default-Arg Lambdas (`misc`):**
   - Loop အတွင်း `lambda q=sq: ...` မသုံးရ။ `functools.partial(asyncio.to_thread, fn, sq, ...)` ကိုသာ သုံးရမည်။

---

## 3. Security & Test Rules (`資安掃描與測試規則`)
1. **Bandit (`資安掃描`):** `bandit -r agents/ api/ harness/ llm/ tools/ launcher.py guardrail_gate.py mcp_server.py -s B108,B110,B310,B404,B603,B607,B608` တွင် issue `0` ဖြစ်ရမည်။
2. **Unit Tests (`單元測試`):** `python3 -m unittest discover -s tests -v` အားလုံး PASS ဖြစ်ရမည်။
3. **Eval Suite (`評估測試`):** `python3 evals/run.py --min-score 0.90` တွင် Score >= 90% ရရမည်။

---

## 4. Mandatory Pre-Commit / Pre-Release Checklist (`提交前必檢清單`)
Blueprint Script (`create_personal_agent_blueprint-*.py`) သို့မဟုတ် Project Code ကို ပြင်ဆင်ပြီးတိုင်း Commit / Push မလုပ်မီ အောက်ပါ Command များကို **အားလုံး** စစ်ဆေးရမည်-

```bash
# 1. Blueprint Script ကိုယ်တိုင်နှင့် Self-Test စစ်ဆေးခြင်း
ruff check create_personal_agent_blueprint-v18.py
mypy create_personal_agent_blueprint-v18.py
python3 create_personal_agent_blueprint-v18.py --self-test

# 2. Repository တစ်ခုလုံး၏ GitHub CI Checks စစ်ဆေးခြင်း
ruff check .
mypy agents/ api/ harness/ llm/ tools/ launcher.py demo.py main.py guardrail_gate.py mcp_server.py
bandit -r agents/ api/ harness/ llm/ tools/ launcher.py guardrail_gate.py mcp_server.py -s B108,B110,B310,B404,B603,B607,B608
python3 -m unittest discover -s tests -v
python3 evals/run.py --min-score 0.90
```
