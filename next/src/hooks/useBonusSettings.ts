"use client";

import { useEffect, useSyncExternalStore } from "react";
import { createBonusStore, type BonusValues } from "@/lib/money/bonusStore";
import { fetchData } from "@/tools/fetchData";

export type BonusSettings = BonusValues & {
  /**
   * Числа уже известны (пришли с сервера либо взяты из прошлого визита).
   * Пока false — показывать текст БЕЗ цифры.
   */
  loaded: boolean;
};

/**
 * useBonusSettings — реальные размеры бонусов из админки
 * (GET /api/plans/bonus-settings/, публично, без авторизации).
 *
 * Зачем: раньше «5 кредитов за регистрацию» было захардкожено в i18n-строках
 * ru/en/kg. Админ менял число в /admin-new, а сайт продолжал обещать старое.
 *
 * Почему нет числового значения по умолчанию. Оно тут было — и оказалось той
 * же граблей: клиент снизил бонус в админке до 10, а страница входа первую
 * долю секунды показывала зашитые 20 и только потом подставляла настоящее
 * число. Обещать сумму, которой нет, нельзя даже на мгновение, поэтому до
 * ответа сервера числа считаются неизвестными (loaded=false), а тексты
 * показывают вариант без цифры.
 *
 * Прошлый ответ сохраняется в localStorage, так что «без цифры» видно только
 * в самый первый визит: дальше первый кадр сразу с числом, пусть и с прошлой
 * загрузки — это настоящее значение сервера, а не выдуманная константа. Сервер
 * при этом спрашиваем на каждой загрузке страницы (см. lib/money/bonusStore.ts).
 */

const store = createBonusStore(
  async () => {
    const res = await fetchData("plans/bonus-settings/", "GET", null, false);
    return res?.ok ? res.data : null;
  },
  () => (typeof window === "undefined" ? null : window.localStorage),
);

/** Сервер и гидрация: чисел ещё нет — разметка совпадает у всех. */
const unknown = () => null;

/**
 * retryOn — при его смене спросим ещё раз, если сервер до сих пор не ответил (сбой при
 * загрузке страницы). Полученный ответ повторно не запрашивается.
 */
export function useBonusSettings(retryOn?: unknown): BonusSettings {
  const value = useSyncExternalStore(store.subscribe, store.snapshot, unknown);

  useEffect(() => {
    void store.refresh();
  }, [retryOn]);

  return {
    welcome_bonus: value?.welcome_bonus ?? 0,
    daily_free_credits: value?.daily_free_credits ?? 0,
    loaded: value !== null,
  };
}
