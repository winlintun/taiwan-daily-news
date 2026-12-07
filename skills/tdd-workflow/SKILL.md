---
name: tdd-workflow
description: Mandatory Test-Driven Development (TDD — 測試驅動開發) Red -> Green -> Refactor discipline for all code changes and bug fixes.
---
# TDD Workflow (Mandatory — 測試驅動開發鐵律)

> **Iron Law:** Failing test (RED) မရေးဘဲ / fail ဖြစ်ကြောင်း မစစ်ဆေးဘဲ production code တစ်ကြောင်းမှ မရေးရ။

## 1. RED Phase (失敗測試 — ကျရှုံးသော Test အရင်ရေးပါ)
- Feature အသစ် သို့မဟုတ် Bug ကို ပြန်လည်ဖော်ထုတ်နိုင်သော minimal `pytest` test တစ်ခု အရင်ရေးပါ။
- `pytest_runner(test_path=..., expected_red=True)` (သို့) `mcp__workforce__run_tdd_tests(task_id=..., phase="red")` ဖြင့် run ပြီး **တကယ် fail ဖြစ်ကြောင်း** (`phase_satisfied=True`, `passed=False`) အတည်ပြုပါ။
- Test က မရေးရသေးခင်ကတည်းက pass ဖြစ်နေလျှင် test မမှန်ပါ — assertion ကို ပြန်စစ်ပါ။

## 2. GREEN Phase (通過測試 — အနည်းဆုံးကုဒ်ဖြင့် Pass ဖြစ်အောင်ရေးပါ)
- RED test pass ဖြစ်ရန် လိုအပ်သော **minimal production code** ကိုသာ ရေးပါ။
- `pytest_runner(test_path=..., expected_red=False)` (သို့) `mcp__workforce__run_tdd_tests(task_id=..., phase="green")` ဖြင့် run ပြီး **test အားလုံး pass ဖြစ်ကြောင်း** (`passed=True`, `failed_count=0`) အတည်ပြုပါ။

## 3. REFACTOR Phase (重構 — Test Green ဖြစ်နေစဉ် သန့်ရှင်းပါ)
- Duplication လျှော့ပါ၊ naming/types သန့်ရှင်းပါ (`ruff`, `mypy`)။
- Refactor လုပ်ပြီးတိုင်း `pytest_runner` ပြန် run ၍ GREEN ဖြစ်နေဆဲဖြစ်ကြောင်း အတည်ပြုပါ။

## 4. Forbidden Anti-Patterns (တားမြစ်ချက်များ)
- Failing assertion ကို ဖျက်ခြင်း သို့မဟုတ် လျှော့ချခြင်း မပြုရ။
- Test target ကို mock ဖြင့် အစားထိုးပြီး fake pass မလုပ်ရ။
- RED နှင့် GREEN နှစ်ခုလုံး verified မဖြစ်ဘဲ Planner step ကို `Done` မလုပ်ရ။
