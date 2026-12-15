"use client";

import { useCallback, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useMoneyState } from "@/hooks/useCurrency";
import type { Currency } from "@/lib/currency";
import {
  type MoneyWords,
  creditsMoneyText,
  kgsMoneyText,
  tariffName,
} from "@/lib/money/format";

/**
 * Денежный эквивалент кредитов в валюте показа (ТЗ Fara 03.12.2026).
 *
 *   approx(38)  → «≈ 30–38 сом» (не покупал) или «≈ 38 сом» (по своему тарифу); null — нечего показать.
 *   hint        → пояснение: почему диапазон или по какому тарифу посчитано.
 *   paid()      → «≈ 450 сом» — оплаченный остаток баланса (бонусы не входят).
 *
 * Одна точка расчёта для всех разделов: смена валюты в шапке пересчитывает всё сразу.
 */
export function useCreditMoney() {
  const { currency, rate, usdRate, creditValue } = useMoneyState();
  const { t, i18n } = useTranslation("common");
  const lang = i18n.language || "ru";

  const words = useCallback(
    (cur: Currency): MoneyWords => ({
      unit:
        cur === "RUB"
          ? t("money.unit_rub", { defaultValue: "₽" })
          : cur === "USD"
            ? t("money.unit_usd", { defaultValue: "USDT" })
            : t("money.unit_kgs", { defaultValue: "сом" }),
      upTo: t("money.up_to", { defaultValue: "до" }),
    }),
    [t]
  );

  const rates = useMemo(() => ({ rub: rate, usd: usdRate }), [rate, usdRate]);

  const approx = useCallback(
    (credits: number | null | undefined): string | null =>
      credits == null ? null : creditsMoneyText(credits, creditValue, currency, rates, words(currency)),
    [creditValue, currency, rates, words]
  );

  const own = creditValue?.own ?? null;
  const mode: "own" | "range" | null = own ? "own" : creditValue?.range ? "range" : null;

  const hint = useMemo(() => {
    if (own) {
      const list = own.tariffs.map((n) => tariffName(n, lang)).filter(Boolean);
      if (list.length > 1) return t("money.hint_own_many", { tariffs: list.join(", ") });
      if (list.length === 1) return t("money.hint_own", { tariff: list[0] });
    }
    return t("money.hint_range", {
      defaultValue:
        "Стоимость зависит от выбранного тарифа. Чем больше пакет кредитов, тем дешевле обходится генерация.",
    });
  }, [own, lang, t]);

  /** Оплаченный остаток баланса в валюте показа; null — оплаченных кредитов нет. */
  const paid = useCallback((): string | null => {
    if (!own || own.paidCredits <= 0 || own.paidKgs <= 0) return null;
    return kgsMoneyText(own.paidKgs, currency, rates, words(currency));
  }, [own, currency, rates, words]);

  /** Эквивалент, записанный в момент операции (история): своя валюта, свой курс. */
  const stored = useCallback(
    (m: { cur: string; lo: number; hi: number } | null | undefined): string | null => {
      if (!m || (m.cur !== "KGS" && m.cur !== "RUB" && m.cur !== "USD")) return null;
      const cur = m.cur as Currency;
      // Суммы уже в своей валюте: курс 1.
      return creditsMoneyText(
        1,
        { range: { min: m.lo, max: m.hi }, own: null, displayCurrency: "" },
        "KGS",
        { rub: 1, usd: 1 },
        words(cur)
      );
    },
    [words]
  );

  return { currency, approx, hint, mode, paid, stored, ready: creditValue !== null };
}
