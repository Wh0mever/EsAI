"use client";

import { useTranslation } from "react-i18next";

/**
 * Полоса «Скидка N% действует ещё …» над пакетами. Скидка по промокоду живёт днями —
 * пишем «6 дн. 23 ч», а не «10079:59»; скидка «при уходе» — минутами (мм:сс).
 * Сервер применяет скидку только при оплате в сомах — для рублей и крипты так и пишем.
 */
export function formatTimeLeft(totalSeconds: number, t: (k: string, o?: Record<string, unknown>) => string): string {
  const s = Math.max(0, Math.floor(totalSeconds));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d > 0) return t("discountBanner.days", { d, h, defaultValue: "{{d}} дн. {{h}} ч" });
  if (h > 0) return t("discountBanner.hours", { h, m, defaultValue: "{{h}} ч {{m}} мин" });
  const ss = s % 60;
  return `${String(m).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
}

export default function DiscountBanner({
  percent,
  secondsLeft,
  source,
  code,
  kgsOnly = false,
  variant = "inline",
}: {
  percent: number;
  secondsLeft: number;
  source: "exit" | "promo";
  code?: string;
  /** Выбрана не сомовая валюта — напомнить, что скидка только при оплате в сомах. */
  kgsOnly?: boolean;
  /** strip — во всю ширину вверху страницы; inline — плашка над пакетами. */
  variant?: "strip" | "inline";
}) {
  const { t } = useTranslation("common");
  const time = formatTimeLeft(secondsLeft, t);
  let text: string;
  if (source === "promo") {
    text = kgsOnly
      ? t("discountBanner.promo_kgs_only", {
          percent,
          code,
          time,
          defaultValue: "🎁 Скидка {{percent}}% по промокоду {{code}} — при оплате в сомах · ещё {{time}}",
        })
      : t("discountBanner.promo", {
          percent,
          code,
          time,
          defaultValue: "🎁 Скидка {{percent}}% на пакет по промокоду {{code}} · ещё {{time}}",
        });
  } else {
    text = kgsOnly
      ? t("exitDiscount.banner_kgs_only", {
          percent,
          time,
          defaultValue: "Скидка {{percent}}% действует только при оплате в сомах · ещё {{time}}",
        })
      : t("exitDiscount.banner", { percent, time, defaultValue: "Скидка {{percent}}% действует ещё {{time}}" });
  }
  if (variant === "strip") {
    return (
      <div role="status" className="sticky top-0 z-50 w-full bg-accent px-4 py-2 text-center text-sm font-semibold text-on-accent">
        {text}
      </div>
    );
  }
  return (
    <div role="status" className="rounded-xl border border-accent/50 bg-accent/10 px-4 py-2.5 text-sm font-semibold text-accent-strong">
      {text}
    </div>
  );
}
