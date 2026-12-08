// Подписки на /pricing: чистые помощники витрины (subscriptions.ts).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/subscriptions.test.mjs
import "./vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const s = await import("./subscriptions.ts");

const period = (price, credits) => ({ price, credits, price_per_month: price });
const plan = (id, month, year, extra = {}) => ({
  id,
  code: `p${id}`,
  name: "Плюс",
  name_en: "Plus",
  name_kg: "",
  description: "Для работы",
  description_en: "",
  description_kg: "Иш үчүн",
  weekly_credits: 350,
  monthly_credits: 1500,
  featured: false,
  currency: "KGS",
  periods: {
    ...(month ? { month: period(month, 1500) } : {}),
    ...(year ? { year: period(year, 18250) } : {}),
  },
  examples: [],
  ...extra,
});

test("название и подпись на языке страницы; перевода нет — русское", () => {
  const p = plan(1, "990.00", "9990.00");
  assert.equal(s.pickName(p, "en"), "Plus");
  assert.equal(s.pickName(p, "kg"), "Плюс");
  assert.equal(s.pickName(p, "ru"), "Плюс");
  assert.equal(s.pickDescription(p, "en"), "Для работы");
  assert.equal(s.pickDescription(p, "kg"), "Иш үчүн");
  assert.equal(s.pickDescription({ description: "" }, "ru"), "");
});

test("периоды тарифа и выгода года", () => {
  assert.deepEqual(s.periodsOf(plan(1, "990.00", "9990.00")), ["month", "year"]);
  assert.deepEqual(s.periodsOf(plan(1, null, "9990.00")), ["year"]);
  // 9990 против 12 × 990 = 11880 → 16 %.
  assert.equal(s.yearSavingPct(plan(1, "990.00", "9990.00")), 16);
  assert.equal(s.yearSavingPct(plan(1, "990.00", null)), null);
  // Год дороже двенадцати месяцев — выгоды нет, подписи не будет.
  assert.equal(s.yearSavingPct(plan(1, "100.00", "1300.00")), null);
  assert.equal(s.bestYearSaving([plan(1, "990.00", "9990.00"), plan(2, "490.00", "3990.00")]), 32);
  assert.equal(s.bestYearSaving([plan(1, "990.00", null)]), null);
});

test("что можно сделать с тарифом: оформить, продлить, сменить после конца", () => {
  const ref = (id) => ({ id, code: `p${id}`, name: "x", name_en: "", name_kg: "" });
  assert.deepEqual(s.planAction(null, { id: 1 }, "month"), { kind: "buy" });
  const current = { active: true, plan: ref(1), period: "month", ends_at: "2027-01-07T00:00:00Z" };
  assert.deepEqual(s.planAction(current, { id: 1 }, "month"), { kind: "renew" });
  assert.deepEqual(s.planAction(current, { id: 1 }, "year"), { kind: "blocked", until: "2027-01-07T00:00:00Z" });
  assert.deepEqual(s.planAction(current, { id: 2 }, "month"), { kind: "blocked", until: "2027-01-07T00:00:00Z" });
  // Оплачена следом — считаем от неё: продлевается она, а не текущая.
  const queued = {
    ...current,
    next: { plan: ref(2), period: "year", weekly_credits: 700, starts_at: "2027-01-07T00:00:00Z", ends_at: "2028-01-07T00:00:00Z" },
  };
  assert.deepEqual(s.planAction(queued, { id: 2 }, "year"), { kind: "renew" });
  assert.deepEqual(s.planAction(queued, { id: 1 }, "month"), { kind: "blocked", until: "2028-01-07T00:00:00Z" });
  assert.deepEqual(s.planAction({ active: false }, { id: 1 }, "month"), { kind: "buy" });
});

test("доля нормы недели, дата и сумма для людей", () => {
  assert.equal(s.weekLeftShare({ index: 0, credits: 350, left: 175, ends_at: "" }), 0.5);
  assert.equal(s.weekLeftShare({ index: 0, credits: 350, left: 500, ends_at: "" }), 1);
  assert.equal(s.weekLeftShare({ index: 0, credits: 0, left: 0, ends_at: "" }), 0);
  assert.equal(s.weekLeftShare(null), 0);
  assert.equal(s.shortDate("2026-12-15T10:00:00Z", "ru"), "15.12.2026");
  assert.equal(s.shortDate("2026-12-15T10:00:00Z", "en"), "15/12/2026");
  assert.equal(s.shortDate("", "ru"), "");
  assert.equal(s.shortDate("нет", "ru"), "");
  const nb = (v) => v.replace(/[  ]/g, " ");
  assert.equal(nb(s.somAmount("9990.00")), "9 990");
  assert.equal(nb(s.somAmount(490)), "490");
  assert.equal(s.somAmount("x"), "0");
});
