# Pre-Flight Checklist (起飛前檢查清單 — ပရောဂျက် မစမီ မေးရမည့် မေးခွန်းများ)

> **Rule:** ဤမေးခွန်းများ မဖြေရသေးဘဲ / `python3 guardrail_gate.py` မအောင်မြင်ဘဲ ကုဒ် မရေးရ။

## 1. Goal & Problem Clarity (ရည်မှန်းချက် နှင့် ပြဿနာ)
- [ ] **Goal:** ဒီပရောဂျက် (သို့) Feature ပြီးရင် ဘာရလဒ် ထွက်မလဲ?
- [ ] **Problem:** ဘယ်သူ့ရဲ့ ဘယ်ပြဿနာကို ဖြေရှင်းမှာလဲ?
- [ ] **Success Metric:** အောင်မြင်ကြောင်း ဘာနဲ့ တိုင်းတာမလဲ?

## 2. Scope & Non-Goals (အကျုံးဝင်မှု နှင့် မလုပ်မည့်အရာ)
- [ ] **In-Scope:** မဖြစ်မနေ ပါရမည့် MVP အပိုင်းက ဘာလဲ?
- [ ] **Non-Goals:** Scope creep မဖြစ်အောင် ဘာတွေကို အခုမလုပ်ဘဲ ချန်ထားမလဲ?

## 3. PGS v1 Personal Guardrails (ကိုယ်ရေးအလေ့အထ ထိန်းချုပ်မှု)
- [ ] **WIP Limit = 1:** လက်ရှိ active project တစ်ခုတည်းပဲ ဖြစ်ရမည် (မဟုတ်လျှင် `ideas/parking_lot.md` ထဲ ၇ ရက် ထည့်ထားပါ)။
- [ ] **DIY / BUY / AGENT / DELEGATE:** ရှိပြီးသား tool ရှိလား? AI Agent ခိုင်းလို့ရလား? ကိုယ်တိုင်ရေးဖို့ တန်ဖိုးရှိလား?
- [ ] **Time-Box (2h) & DoD:** ၂ နာရီအတွင်း ပြီးနိုင်မယ့် small step ခွဲပြီးပြီလား?

## 4. Data & Security Check
- [ ] **Protected Data:** `data/`, `backups/`, `*.db`, `.env` ဖိုင်များကို မထိခိုက်ကြောင်း သေချာပြီလား?
- [ ] **Gate Command:** `python3 guardrail_gate.py` -> `[PGS v1 PASS]` ရပြီလား?
