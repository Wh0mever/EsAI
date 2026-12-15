"use client";

import { useTranslation } from "react-i18next";
import { useCreditMoney } from "@/hooks/useCreditMoney";

/**
 * Оплаченный остаток баланса в деньгах — для чипов баланса видеостудии и
 * склейки (ТЗ Fara 03.12.2026, п. 4). Считает только useCreditMoney.paid():
 * бонусные кредиты не входят, и это не сумма к возврату — так и говорит
 * подсказка (money.balance_note).
 *
 *   text  — «≈ 449 сом» (рядом с кредитами, мельче и тише);
 *   label — «≈ 449 сом — оплаченные кредиты» (где есть место — колонка);
 *   title — label + пояснение, для title и экранного диктора.
 *
 * null — оплаченных кредитов нет или считать не из чего: ничего не рисуем.
 */
export function usePaidMoney(): { text: string; label: string; title: string } | null {
  const { t } = useTranslation("common", { useSuspense: false });
  const money = useCreditMoney();
  const text = money.paid();
  if (!text) return null;
  const label = t("money.balance_paid", { ns: "common", defaultValue: "{{money}} — оплаченные кредиты", money: text });
  const note = t("money.balance_note", {
    ns: "common",
    defaultValue: "Ориентир по цене вашего тарифа, не сумма к возврату. Бонусные кредиты сюда не входят.",
  });
  return { text, label, title: `${label}. ${note}` };
}
