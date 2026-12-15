// Денежный эквивалент кредитов (ТЗ Fara 03.12.2026): разбор ответа, перевод, округление до целых.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/money/format.test.mjs
import "../vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const m = await import("./format.ts");

const W = { unit: "сом", upTo: "до" };
const RATES = { rub: 0.95, usd: 0.0115 };
// Тарифы прода 15.12: Про 499/500, Премиум 999/1200, Максимум 1999/2500.
const RANGE = m.parseCreditValue({ range: { min: String(1999 / 2500), max: String(499 / 500) }, own: null });
const PRO = m.parseCreditValue({
  range: { min: "0.7996", max: "0.998" },
  own: { per_credit: "0.998", tariffs: [{ ru: "⭐ Про", en: "⭐ Pro", kg: "⭐ Про" }], paid_credits: 450, paid_kgs: "449.1" },
  display_currency: "rub",
});

test("parseCreditValue: строки-числа, валюта, битые поля → null", () => {
  assert.deepEqual(RANGE.range, { min: 1999 / 2500, max: 499 / 500 });
  assert.equal(RANGE.own, null);
  assert.equal(PRO.own.perCredit, 0.998);
  assert.equal(PRO.own.paidCredits, 450);
  assert.equal(PRO.displayCurrency, "RUB");
  const bad = m.parseCreditValue({ range: { min: "x", max: 1 }, own: { per_credit: 0 }, display_currency: "EUR" });
  assert.equal(bad.range, null);
  assert.equal(bad.own, null);
  assert.equal(bad.displayCurrency, "");
  assert.deepEqual(m.parseCreditValue(null), { range: null, own: null, displayCurrency: "" });
  assert.equal(m.parseCreditValue({ range: { min: 2, max: 1 } }).range, null);
});

test("пример из ТЗ: 38 кр — новичку диапазон, покупателю Про — одна сумма", () => {
  assert.equal(m.creditsMoneyText(38, RANGE, "KGS", RATES, W), "≈ 30–38 сом");
  assert.equal(m.creditsMoneyText(38, PRO, "KGS", RATES, W), "≈ 38 сом");
  assert.equal(m.creditsMoneyText(76, RANGE, "KGS", RATES, W), "≈ 61–76 сом");
});

test("валюта показа: рубли и USDT по курсу страницы пополнения", () => {
  assert.equal(m.creditsMoneyText(38, RANGE, "RUB", RATES, { unit: "₽", upTo: "до" }), "≈ 29–36 ₽");
  assert.equal(m.creditsMoneyText(500, PRO, "USD", RATES, { unit: "USDT", upTo: "до" }), "≈ 6 USDT");
});

test("мелочь в USDT: целые числа без «0–0»", () => {
  const U = { unit: "USDT", upTo: "до" };
  assert.equal(m.creditsMoneyText(38, RANGE, "USD", RATES, U), "< 1 USDT");
  assert.equal(m.creditsMoneyText(100, RANGE, "USD", RATES, U), "≈ 1 USDT");
  assert.equal(m.creditsMoneyText(50, RANGE, "USD", RATES, U), "≈ до 1 USDT");
  assert.equal(m.creditsMoneyText(300, RANGE, "USD", RATES, U), "≈ 3 USDT");
});

test("округляется только показ; большие суммы с разрядами", () => {
  assert.deepEqual(m.shape(29.5, 37.9), { kind: "range", lo: 30, hi: 38 });
  assert.deepEqual(m.shape(37.6, 37.9), { kind: "single", value: 38 });
  assert.equal(m.creditsMoneyText(2500, RANGE, "KGS", RATES, W), `≈ ${m.intText(1999)}–${m.intText(2495)} сом`);
  assert.match(m.intText(1999), /^1\D999$/);
});

test("нечего показать: нет тарифов, 0 и отрицательные кредиты, мусор", () => {
  const none = m.parseCreditValue({});
  assert.equal(m.creditsMoneyText(38, none, "KGS", RATES, W), null);
  assert.equal(m.creditsMoneyText(0, RANGE, "KGS", RATES, W), null);
  assert.equal(m.creditsMoneyText(-5, RANGE, "KGS", RATES, W), null);
  assert.equal(m.creditsMoneyText(Number.NaN, RANGE, "KGS", RATES, W), null);
  assert.equal(m.creditsMoneyText(38, null, "KGS", RATES, W), null);
  assert.equal(m.shape(0, 0), null);
});

test("оплаченный остаток баланса в валюте показа", () => {
  assert.equal(m.kgsMoneyText(449.1, "KGS", RATES, W), "≈ 449 сом");
  assert.equal(m.kgsMoneyText(449.1, "RUB", RATES, { unit: "₽", upTo: "до" }), "≈ 427 ₽");
  assert.equal(m.kgsMoneyText(0, "KGS", RATES, W), null);
});

test("tariffName: язык интерфейса, запасное — русское", () => {
  const n = { ru: "Про", en: "Pro", kg: "" };
  assert.equal(m.tariffName(n, "en"), "Pro");
  assert.equal(m.tariffName(n, "kg"), "Про");
  assert.equal(m.tariffName(n, "ru-RU"), "Про");
});
