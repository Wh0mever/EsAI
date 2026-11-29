"use client";

import { useEffect, useState } from "react";
import { fetchData } from "@/tools/fetchData";
import { getOrCreateDeviceKey } from "@/tools/deviceKey";

/**
 * Действующая скидка на покупку пакета: «при уходе со страницы тарифов» или по
 * промокоду-ссылке (сервер: GET plans/exit-discount/status/, поле active).
 *
 * Для витрин, где нет попапа «при уходе» (тарифы студии, окно пополнения): только
 * узнать скидку и показать цену с ней. Сервер применяет её сам при оплате в сомах —
 * витрина лишь не должна обещать другую сумму.
 */
export type ActiveDiscount = {
  percent: number;
  expiresAt: string;
  /** exit — «при уходе» (минуты), promo — промокод-ссылка (дни). */
  source: "exit" | "promo";
  code: string;
};

type StatusResponse = {
  active: { percent: number; expires_at: string; source?: string; code?: string } | null;
};

/** Событие «скидка изменилась» (код из ссылки только что применился) — витрины переспрашивают сервер. */
export const DISCOUNT_UPDATED_EVENT = "esai:discount-updated";

export function useActiveDiscount(enabled: boolean = true) {
  const [discount, setDiscount] = useState<ActiveDiscount | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const bump = () => setVersion((v) => v + 1);
    window.addEventListener(DISCOUNT_UPDATED_EVENT, bump);
    return () => window.removeEventListener(DISCOUNT_UPDATED_EVENT, bump);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    (async () => {
      const deviceKey = getOrCreateDeviceKey();
      const res = await fetchData<StatusResponse>("plans/exit-discount/status/", "GET", null, true, {
        "X-Device-Key": deviceKey,
      });
      if (cancelled) return;
      const a = res.ok ? res.data?.active : null;
      setDiscount(
        a && a.percent
          ? { percent: a.percent, expiresAt: a.expires_at, source: a.source === "promo" ? "promo" : "exit", code: a.code || "" }
          : null,
      );
    })();
    return () => {
      cancelled = true;
    };
  }, [enabled, version]);

  // Остаток считаем от expires_at (а не убавляем счётчик): обновление страницы не расходится с сервером.
  useEffect(() => {
    if (!discount) return;
    const compute = () =>
      setSecondsLeft(Math.max(0, Math.floor((new Date(discount.expiresAt).getTime() - Date.now()) / 1000)));
    compute();
    const id = window.setInterval(compute, 1000);
    return () => window.clearInterval(id);
  }, [discount]);

  const live = discount && secondsLeft > 0 ? discount : null;
  return { discount: live, secondsLeft };
}

/** Цена со скидкой — так же, как считает сервер (до копеек). */
export function discounted(price: number, percent: number): number {
  return Math.round(price * (1 - percent / 100) * 100) / 100;
}
