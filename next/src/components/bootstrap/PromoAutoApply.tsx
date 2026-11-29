"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { useTranslation } from "react-i18next";
import Cookies from "js-cookie";
import { fetchData } from "@/tools/fetchData";
import { DISCOUNT_UPDATED_EVENT } from "@/hooks/useActiveDiscount";

/**
 * Промокод из ссылки (cookie esai_promo) для того, кто уже вошёл.
 *
 * Новому аккаунту код применяет сервер при регистрации. Но по ссылке приходят и
 * люди с аккаунтом — им код раньше молча не применялся. Здесь: вошёл и есть
 * cookie — активируем один раз, cookie убираем (успех или отказ: «уже
 * активирован», «только новым»), и показываем, что получилось.
 * Сеть упала — cookie остаётся, попробуем на следующей странице.
 */
type Answer = {
  ok?: boolean;
  kind?: string;
  credited?: number;
  message?: string;
  discount?: { percent: number; expires_at: string };
};
type Status = { active: { percent: number; expires_at: string; source?: string; code?: string } | null };

export default function PromoAutoApply() {
  const pathname = usePathname();
  const { t } = useTranslation("common");
  const [toast, setToast] = useState<string | null>(null);
  // Ссылка «К тарифам» — только у скидки: кредиты уже на балансе, идти некуда.
  const [toPricing, setToPricing] = useState(false);

  useEffect(() => {
    const code = (Cookies.get("esai_promo") || "").trim();
    if (!code || !Cookies.get("access") || pathname?.startsWith("/auth/")) return;
    let alive = true;
    (async () => {
      const res = await fetchData<Answer>("users/promo/activate/", "POST", { code }, true);
      if (!alive || res.status === 0) return;
      Cookies.remove("esai_promo");
      Cookies.remove("esai_promo", { path: "/" });
      const until = (iso: string) =>
        new Date(iso).toLocaleDateString(undefined, { day: "2-digit", month: "2-digit" });
      if (res.ok && res.data?.discount) {
        // Цены на открытой витрине — пересчитать со скидкой.
        window.dispatchEvent(new Event(DISCOUNT_UPDATED_EVENT));
        setToPricing(true);
        setToast(
          t("promo.discount_activated", {
            percent: res.data.discount.percent,
            date: until(res.data.discount.expires_at),
            defaultValue: "🎁 Скидка {{percent}}% на покупку кредитов активирована — до {{date}}",
          }),
        );
        return;
      }
      if (res.ok && res.data?.ok && Number(res.data.credited) > 0) {
        setToast(t("promo.credited", { count: Number(res.data.credited), defaultValue: "Начислено {{count}} кредитов" }));
        return;
      }
      // Новому аккаунту код уже применил сервер при регистрации — напомним о скидке.
      const st = await fetchData<Status>("plans/exit-discount/status/", "GET", null, true);
      const a = st.ok ? st.data?.active : null;
      if (alive && a && a.source === "promo" && (a.code || "").toUpperCase() === code.toUpperCase()) {
        setToPricing(true);
        setToast(
          t("promo.discount_activated", {
            percent: a.percent,
            date: until(a.expires_at),
            defaultValue: "🎁 Скидка {{percent}}% на покупку кредитов активирована — до {{date}}",
          }),
        );
      }
    })();
    return () => {
      alive = false;
    };
  }, [pathname, t]);

  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 9000);
    return () => window.clearTimeout(id);
  }, [toast]);

  if (!toast) return null;
  return (
    <div
      role="status"
      className="fixed inset-x-0 top-4 z-[1150] mx-auto flex w-[min(92vw,460px)] items-start gap-3 rounded-2xl border border-accent bg-surface px-4 py-3 shadow-2xl"
    >
      <p className="min-w-0 flex-1 text-sm font-semibold leading-snug text-foreground">{toast}</p>
      {toPricing && (
        <a
          href="/pricing"
          className="shrink-0 rounded-full bg-accent px-3 py-1.5 text-xs font-bold text-on-accent hover:brightness-105"
        >
          {t("promo.to_pricing", { defaultValue: "К тарифам" })}
        </a>
      )}
      <button
        type="button"
        onClick={() => setToast(null)}
        aria-label={t("common.close", { defaultValue: "Закрыть" })}
        className="shrink-0 rounded-full px-1.5 text-lg leading-none text-muted hover:text-foreground"
      >
        ×
      </button>
    </div>
  );
}
