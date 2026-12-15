/**
 * Денежный эквивалент кредитов (ТЗ Fara 03.12.2026) — чистые функции, без React.
 *
 * Только показ: списания идут в кредитах. Цена кредита приходит с сервера
 * (GET /api/plans/credit-value/, core/plans/money.py) в сомах — обычная цена
 * тарифа без акций и промокодов. Здесь — перевод в валюту показа по курсу
 * страницы пополнения и округление до целых (только при показе).
 */
import type { Currency } from "@/lib/currency";

export type TariffName = { ru: string; en: string; kg: string };

export type CreditValue = {
  /** диапазон цены кредита среди продающихся тарифов, сом */
  range: { min: number; max: number } | null;
  /** человек покупал: цена кредита его тарифа и оплаченный остаток */
  own: { perCredit: number; tariffs: TariffName[]; paidCredits: number; paidKgs: number } | null;
  /** валюта, которую сервер помнит за человеком ("" — не выбирал) */
  displayCurrency: Currency | "";
};

export type MoneyRates = { rub: number; usd: number };

const num = (v: unknown): number => {
  const n = typeof v === "string" ? Number(v) : typeof v === "number" ? v : NaN;
  return Number.isFinite(n) ? n : NaN;
};

function names(raw: unknown): TariffName[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((n) => ({
      ru: String((n as TariffName | null)?.ru ?? ""),
      en: String((n as TariffName | null)?.en ?? ""),
      kg: String((n as TariffName | null)?.kg ?? ""),
    }))
    .filter((n) => n.ru || n.en || n.kg);
}

/** Ответ сервера → CreditValue. Битые поля отбрасываем: лучше без эквивалента, чем с неверным. */
export function parseCreditValue(raw: unknown): CreditValue {
  const r = (raw ?? {}) as Record<string, unknown>;
  const range = r.range as Record<string, unknown> | null | undefined;
  const min = num(range?.min);
  const max = num(range?.max);
  const own = r.own as Record<string, unknown> | null | undefined;
  const per = num(own?.per_credit);
  const cur = String(r.display_currency ?? "").toUpperCase();
  return {
    range: Number.isFinite(min) && Number.isFinite(max) && min > 0 && max >= min ? { min, max } : null,
    own:
      own && Number.isFinite(per) && per > 0
        ? {
            perCredit: per,
            tariffs: names(own.tariffs),
            paidCredits: Math.max(0, Math.floor(num(own.paid_credits) || 0)),
            paidKgs: Math.max(0, num(own.paid_kgs) || 0),
          }
        : null,
    displayCurrency: cur === "KGS" || cur === "RUB" || cur === "USD" ? (cur as Currency) : "",
  };
}

/** Стоимость `credits` кредитов в сомах: [от, до]. У покупателя границы совпадают. */
export function kgsBounds(credits: number, value: CreditValue | null): [number, number] | null {
  const n = Number(credits);
  if (!value || !Number.isFinite(n) || n <= 0) return null;
  if (value.own) return [n * value.own.perCredit, n * value.own.perCredit];
  if (!value.range) return null;
  return [n * value.range.min, n * value.range.max];
}

/** Сомы → валюта показа, полная точность. USD — крипта (показывается как USDT). */
export function fromKgs(kgs: number, currency: Currency, rates: MoneyRates): number {
  if (currency === "RUB") return kgs * (rates.rub > 0 ? rates.rub : 0);
  if (currency === "USD") return kgs * (rates.usd > 0 ? rates.usd : 0);
  return kgs;
}

/**
 * Как показать сумму целыми числами.
 *   single — «≈ 38»; range — «≈ 30–38»;
 *   upTo   — нижняя граница округляется в 0: «≈ до 1» вместо «≈ 0–1»;
 *   under1 — вся сумма меньше единицы (мелкая генерация в USDT): «< 1».
 */
export type MoneyShape =
  | { kind: "single"; value: number }
  | { kind: "range"; lo: number; hi: number }
  | { kind: "upTo"; value: number }
  | { kind: "under1" };

export function shape(lo: number, hi: number): MoneyShape | null {
  if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= 0 || lo < 0) return null;
  const a = Math.round(Math.min(lo, hi));
  const b = Math.round(Math.max(lo, hi));
  if (b === 0) return { kind: "under1" };
  if (a === b) return { kind: "single", value: b };
  if (a === 0) return { kind: "upTo", value: b };
  return { kind: "range", lo: a, hi: b };
}

/** Целое число с разрядами — как цены на витрине («1 999»). */
export function intText(n: number, locale = "ru-RU"): string {
  return Math.round(n).toLocaleString(locale);
}

export type MoneyWords = {
  /** «сом», «₽», «USDT» */
  unit: string;
  /** «до» */
  upTo: string;
};

/** «≈ 30–38 сом», «≈ 38 ₽», «≈ до 1 USDT», «< 1 USDT». */
export function moneyText(s: MoneyShape, words: MoneyWords, locale = "ru-RU"): string {
  const u = words.unit;
  switch (s.kind) {
    case "single":
      return `≈ ${intText(s.value, locale)} ${u}`;
    case "range":
      return `≈ ${intText(s.lo, locale)}–${intText(s.hi, locale)} ${u}`;
    case "upTo":
      return `≈ ${words.upTo} ${intText(s.value, locale)} ${u}`;
    case "under1":
      return `< 1 ${u}`;
  }
}

/** Всё сразу: кредиты → текст эквивалента или null (нечего показать). */
export function creditsMoneyText(
  credits: number,
  value: CreditValue | null,
  currency: Currency,
  rates: MoneyRates,
  words: MoneyWords,
  locale = "ru-RU",
): string | null {
  const b = kgsBounds(credits, value);
  if (!b) return null;
  const s = shape(fromKgs(b[0], currency, rates), fromKgs(b[1], currency, rates));
  return s ? moneyText(s, words, locale) : null;
}

/** Сумма в сомах (оплаченный остаток) → текст в валюте показа. */
export function kgsMoneyText(
  kgs: number,
  currency: Currency,
  rates: MoneyRates,
  words: MoneyWords,
  locale = "ru-RU",
): string | null {
  const v = fromKgs(kgs, currency, rates);
  const s = shape(v, v);
  return s ? moneyText(s, words, locale) : null;
}

/** Название тарифа на языке интерфейса (запасное — русское). */
export function tariffName(n: TariffName, lang: string): string {
  const l = (lang || "ru").slice(0, 2);
  return (l === "en" ? n.en : l === "ky" || l === "kg" ? n.kg : n.ru) || n.ru || n.en || n.kg;
}
