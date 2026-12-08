"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { countdownParts } from "@/lib/packageSale";

/**
 * Акция на пакеты (ТЗ Fara 06.12.2026): плашка «−20%» и обратный отсчёт до
 * конца акции. Тикает сама — витрина с пакетами и окнами оплаты раз в
 * секунду целиком не перерисовывается. Время кончилось — плашка исчезает;
 * цену на карточке в ту же секунду возвращает к обычной сама витрина.
 */
function useSecondTick(until: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (until <= Date.now()) return;
    const id = window.setInterval(() => {
      const t = Date.now();
      setNow(t);
      if (t >= until) window.clearInterval(id);
    }, 1000);
    return () => window.clearInterval(id);
  }, [until]);
  return now;
}

function useTimeLeft(endsAt: number): string | null {
  const { t } = useTranslation("common");
  const now = useSecondTick(endsAt);
  const left = endsAt - now;
  if (left <= 0) return null;
  const { days, clock } = countdownParts(left);
  return days > 0
    ? t("packages.sale_days_clock", { d: days, clock, defaultValue: "{{d}} дн. {{clock}}" })
    : clock;
}

/** Под ценой на карточке: «−20% · до конца акции 1 дн. 02:03:04». */
export function SaleCountdown({
  percent,
  endsAt,
  align = "center",
}: {
  percent: number;
  endsAt: number;
  /** start — карусель (цена слева), center — сетка тарифов. */
  align?: "center" | "start";
}) {
  const { t } = useTranslation("common");
  const time = useTimeLeft(endsAt);
  if (!time) return null;
  return (
    <span
      className={`flex flex-wrap items-center gap-x-1.5 gap-y-0.5 text-xs font-medium text-muted ${
        align === "start" ? "justify-start" : "justify-center"
      }`}
    >
      <span className="rounded-full bg-accent px-1.5 py-0.5 text-[11px] font-bold leading-none text-on-accent">
        −{percent}%
      </span>
      <span>{t("packages.sale_ends_in", { defaultValue: "до конца акции" })}</span>
      {/* role=timer — без озвучки каждой секунды (у timer aria-live выключен). */}
      <time role="timer" dateTime={new Date(endsAt).toISOString()} className="font-semibold tabular-nums text-foreground">
        {time}
      </time>
    </span>
  );
}

/** Над карточками: «🔥 Акция: −20% на все пакеты · до конца акции 02:03:04». */
export function SaleStrip({ percent, endsAt, all }: { percent: number; endsAt: number; all: boolean }) {
  const { t } = useTranslation("common");
  const time = useTimeLeft(endsAt);
  if (!time) return null;
  const offer = all
    ? t("packages.sale_all", { percent, defaultValue: "🔥 Акция: −{{percent}}% на все пакеты" })
    : t("packages.sale_some", { percent, defaultValue: "🔥 Акция: скидки на пакеты до −{{percent}}%" });
  return (
    <div className="mx-auto mb-6 flex w-fit max-w-full flex-wrap items-center justify-center gap-x-2 gap-y-1 rounded-2xl border border-accent/50 bg-accent/10 px-4 py-2.5 text-center text-sm font-semibold text-accent-strong">
      <span>{offer}</span>
      <span aria-hidden className="text-accent/60">·</span>
      <span>
        {t("packages.sale_ends_in", { defaultValue: "до конца акции" })}{" "}
        <time role="timer" dateTime={new Date(endsAt).toISOString()} className="tabular-nums">
          {time}
        </time>
      </span>
    </div>
  );
}

/** Подписи для чтения с экрана у зачёркнутой и новой цены. */
export function useSalePriceLabels() {
  const { t } = useTranslation("common");
  return {
    old: t("packages.sale_old_price", { defaultValue: "Обычная цена" }),
    now: t("packages.sale_new_price", { defaultValue: "Цена со скидкой" }),
  };
}
