"use client";

import clsx from "clsx";
import { useTranslation } from "react-i18next";
import { useCurrency } from "@/hooks/useCurrency";
import type { Currency } from "@/lib/currency";

/**
 * Переключатель валюты цен в шапке — на каждой странице (дополнение к ТЗ Fara
 * 03.12.2026): СОМ · РУБ · USDT. Видно сразу, без меню. Валюта общая для
 * вкладки (useCurrency): переключение пересчитывает все суммы на странице,
 * сохраняется для следующих визитов и на сервере (эквивалент в истории).
 * Крипта — только если этот способ оплаты человеку доступен.
 *
 * size: "md" — шапка сайта, "sm" — тесные верхние панели студий и чата.
 */
type Props = { className?: string; size?: "sm" | "md" };

export default function CurrencyToggle({ className, size = "md" }: Props) {
  const { t } = useTranslation("common");
  const { currency, setCurrency, cryptoEnabled } = useCurrency();

  const items: { code: Currency; label: string; title: string }[] = [
    { code: "KGS", label: t("money.switch_kgs", { defaultValue: "СОМ" }), title: t("money.switch_kgs_title", { defaultValue: "Цены в сомах" }) },
    { code: "RUB", label: t("money.switch_rub", { defaultValue: "РУБ" }), title: t("money.switch_rub_title", { defaultValue: "Цены в рублях" }) },
  ];
  if (cryptoEnabled || currency === "USD") {
    items.push({ code: "USD", label: t("money.switch_usd", { defaultValue: "USDT" }), title: t("money.switch_usd_title", { defaultValue: "Цены в USDT (крипта)" }) });
  }

  const label = t("money.switch_label", { defaultValue: "Валюта цен" });
  return (
    <div
      role="group"
      aria-label={label}
      title={label}
      className={clsx(
        "inline-flex shrink-0 items-center rounded-lg border border-border bg-surface-2/80 p-0.5 backdrop-blur",
        className
      )}
    >
      {items.map(({ code, label: text, title }) => {
        const on = currency === code;
        return (
          <button
            key={code}
            type="button"
            aria-pressed={on}
            title={title}
            onClick={() => setCurrency(code)}
            className={clsx(
              "cursor-pointer rounded-md font-semibold tabular-nums transition-colors",
              size === "sm" ? "min-h-7 px-1.5 text-[11px]" : "min-h-9 px-2 text-xs",
              on ? "bg-accent text-on-accent" : "text-muted hover:text-foreground"
            )}
          >
            {text}
          </button>
        );
      })}
    </div>
  );
}
