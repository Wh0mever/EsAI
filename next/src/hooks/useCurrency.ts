"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import { ensureAccess, fetchData, getToken } from "@/tools/fetchData";
import { type CreditValue, parseCreditValue } from "@/lib/money/format";
import {
  Currency,
  CurrencyRateResponse,
  FALLBACK_KGS_TO_RUB_RATE,
  FALLBACK_KGS_TO_USD_RATE,
  KgsMethod,
  convertFromKgs,
  formatPrice,
  getInitialCurrency,
  hasStoredCurrency,
  isManualCurrency,
  parseKgsMethods,
  persistCurrency,
} from "@/lib/currency";

/**
 * useCurrency — общее состояние переключателя валют KGS/RUB (задача клиента:
 * ЮKassa попросила показывать цены и в рублях, см. project_esai_platform_ux).
 *
 * Приоритет: ручной выбор пользователя (CurrencySwitch) > авто-детект по
 * геолокации IP (бэкенд, GET /api/plans/currency-rate/) > дефолт KGS.
 * Ручной выбор ВСЕГДА побеждает — многие пользователи ходят через VPN, и
 * автоопределение может ошибиться (прямое требование клиента).
 *
 * Курс и гео-подсказка запрашиваются ОДИН РАЗ за сессию вкладки (модульный
 * кэш ниже) — компонент может быть смонтирован параллельно в нескольких
 * местах (TokenPackages на /pricing, HomePricingPreview на главной,
 * TopUpModal в чате), не нужно дублировать сетевой запрос за каждым.
 *
 * ⚠️ Это ТОЛЬКО витринный пересчёт цены. Реальная оплата (POST
 * /api/plans/purchase/) всегда идёт через FreedomPay в сомах — см. решение
 * по п.4 задачи в next/src/components/pricing/CurrencySwitch.tsx /
 * TokenPackages.tsx (кнопка покупки скрывается при выбранной RUB).
 */

let inflightRatePromise: Promise<CurrencyRateResponse> | null = null;
let cachedRate: CurrencyRateResponse | null = null;

async function fetchRateOnce(): Promise<CurrencyRateResponse> {
  if (cachedRate) return cachedRate;
  if (inflightRatePromise) return inflightRatePromise;

  inflightRatePromise = (async () => {
    try {
      // auth=true: доступность крипты и выбора способа оплаты в сомах зависит
      // от человека (режим «только сотрудникам» на время проверки).
      const res = await fetchData<CurrencyRateResponse>("plans/currency-rate/", "GET", null, true);
      if (res.ok && res.data && Number.isFinite(Number(res.data.rate_kgs_to_rub))) {
        cachedRate = {
          base_currency: "KGS",
          rate_kgs_to_rub: Number(res.data.rate_kgs_to_rub),
          rate_kgs_to_usd: Number(res.data.rate_kgs_to_usd) || FALLBACK_KGS_TO_USD_RATE,
          crypto_enabled: Boolean(res.data.crypto_enabled),
          suggested_currency: res.data.suggested_currency === "RUB" ? "RUB" : "KGS",
          kgs_methods: parseKgsMethods(res.data.kgs_methods),
        };
        return cachedRate;
      }
    } catch {
      // сеть недоступна — тихо фолбэчимся ниже
    }
    // Запрос не удался — отдаём заглушку, но НЕ запоминаем её: иначе одна
    // неудачная секунда убирала бы способ оплаты до перезагрузки страницы.
    inflightRatePromise = null;
    return {
      base_currency: "KGS",
      rate_kgs_to_rub: FALLBACK_KGS_TO_RUB_RATE,
      rate_kgs_to_usd: FALLBACK_KGS_TO_USD_RATE,
      crypto_enabled: false,
      suggested_currency: "KGS",
      // Без ответа сервера выбора нет: «Пополнить» ведёт на страницу банка, как раньше.
      kgs_methods: [],
    };
  })();

  return inflightRatePromise;
}

// Список способов оплаты в сомах живёт в кэше вкладки, а вкладка с чатом —
// часами. Когда сервер отвечает «способ недоступен», список перечитывают
// (refreshKgsMethods), и все открытые окна выбора должны узнать новый.
const kgsMethodsListeners = new Set<(methods: KgsMethod[]) => void>();

function subscribeKgsMethods(listener: (methods: KgsMethod[]) => void): () => void {
  kgsMethodsListeners.add(listener);
  return () => {
    kgsMethodsListeners.delete(listener);
  };
}

/**
 * Перечитать способы оплаты в сомах с сервера, минуя кэш вкладки.
 *
 * Зачем: выбор способа могут выключить в админке (или оставить только
 * сотрудникам), пока у человека открыта вкладка. Без этого окно выбора из
 * старого кэша предлагало бы кнопки, каждая из которых отвечает отказом, —
 * и заплатить сомами нельзя было бы до перезагрузки страницы.
 */
export async function refreshKgsMethods(): Promise<KgsMethod[]> {
  cachedRate = null;
  inflightRatePromise = null;
  const data = await fetchRateOnce();
  const methods = data.kgs_methods ?? [];
  kgsMethodsListeners.forEach((listener) => listener(methods));
  return methods;
}

// ─── Общая валюта показа (ТЗ Fara 03.12.2026) ─────────────────────────────
//
// Раньше каждая витрина держала валюту в своём useState: переключили на
// странице пополнения — остальные места на странице об этом не знали. Теперь
// валюта одна на вкладку: переключатель в шапке, на витрине или в окне
// пополнения пересчитывает все суммы сразу. Здесь же — цена кредита для
// денежного эквивалента (GET /api/plans/credit-value/).

type MoneyState = {
  currency: Currency;
  rate: number;
  usdRate: number;
  cryptoEnabled: boolean;
  kgsMethods: KgsMethod[];
  rateReady: boolean;
  creditValue: CreditValue | null;
};

const SERVER_STATE: MoneyState = {
  currency: "KGS",
  rate: FALLBACK_KGS_TO_RUB_RATE,
  usdRate: FALLBACK_KGS_TO_USD_RATE,
  cryptoEnabled: false,
  kgsMethods: [],
  rateReady: false,
  creditValue: null,
};

let moneyState: MoneyState | null = null;
const moneyListeners = new Set<() => void>();

function readMoneyState(): MoneyState {
  if (typeof window === "undefined") return SERVER_STATE;
  if (moneyState === null) {
    moneyState = {
      ...SERVER_STATE,
      currency: getInitialCurrency(),
      rate: cachedRate?.rate_kgs_to_rub ?? FALLBACK_KGS_TO_RUB_RATE,
      usdRate: cachedRate?.rate_kgs_to_usd ?? FALLBACK_KGS_TO_USD_RATE,
      cryptoEnabled: cachedRate?.crypto_enabled ?? false,
      kgsMethods: cachedRate?.kgs_methods ?? [],
      rateReady: cachedRate !== null,
    };
  }
  return moneyState;
}

function patchMoneyState(patch: Partial<MoneyState>) {
  const current = readMoneyState();
  const changed = (Object.keys(patch) as (keyof MoneyState)[]).some((k) => current[k] !== patch[k]);
  if (!changed) return;
  moneyState = { ...current, ...patch };
  moneyListeners.forEach((listener) => listener());
}

function subscribeMoney(listener: () => void): () => void {
  moneyListeners.add(listener);
  bootMoney();
  return () => {
    moneyListeners.delete(listener);
  };
}

const getMoneySnapshot = () => readMoneyState();
const getMoneyServerSnapshot = () => SERVER_STATE;

/** Вошёл ли человек — без сети: эквивалент и валюту привязываем к аккаунту только тогда. */
function signedIn(): boolean {
  return Boolean(getToken("access"));
}

/** Валюта показа → сервер: по ней пишется эквивалент списания в истории. Сбой не страшен. */
function saveDisplayCurrency(code: Currency) {
  if (!signedIn()) return;
  void fetchData("plans/display-currency/", "POST", { currency: code }, true).catch(() => {});
}

let creditValueInflight: Promise<void> | null = null;
let creditValueFor: string | null = null;

/** Цена кредита: диапазон тарифов или тариф человека. Перечитывается после покупки и входа. */
export function refreshCreditValue(): Promise<void> {
  if (typeof window === "undefined") return Promise.resolve();
  if (creditValueInflight) return creditValueInflight;
  creditValueInflight = (async () => {
    try {
      const authed = await ensureAccess().catch(() => false);
      const res = await fetchData<unknown>("plans/credit-value/", "GET", null, authed);
      if (!res.ok || !res.data) return;
      const value = parseCreditValue(res.data);
      creditValueFor = getToken("access") || "";
      patchMoneyState({ creditValue: value });
      if (!authed) return;
      // Сервер помнит валюту человека: на новом устройстве (своей ещё нет) — берём её,
      // иначе сообщаем серверу ту, что человек видит здесь.
      const mine = readMoneyState().currency;
      if (value.displayCurrency && freshDevice && !isManualCurrency()) {
        if (value.displayCurrency !== mine && (value.displayCurrency !== "USD" || readMoneyState().cryptoEnabled)) {
          persistCurrency(value.displayCurrency, false);
          patchMoneyState({ currency: value.displayCurrency });
        }
      } else if (value.displayCurrency !== mine) {
        saveDisplayCurrency(mine);
      }
    } catch {
      // без эквивалента страница работает как раньше
    } finally {
      creditValueInflight = null;
    }
    freshDevice = false;
  })();
  return creditValueInflight;
}

let booted = false;
/** До этого визита на устройстве валюта не сохранялась: можно взять ту, что помнит сервер. */
let freshDevice = false;

function bootMoney() {
  if (booted || typeof window === "undefined") return;
  booted = true;
  freshDevice = !hasStoredCurrency();
  void (async () => {
    const data = await fetchRateOnce();
    const state = readMoneyState();
    let currency = state.currency;
    // Доллар выбирается только ради крипты. Если способ выключили (или
    // человек вышел из аккаунта), молча возвращаем сомы — иначе на витрине
    // остались бы долларовые цены без возможности заплатить.
    if (!data.crypto_enabled && currency === "USD") {
      currency = "KGS";
      persistCurrency("KGS", false);
    }
    // Авто-детект по геолокации применяется, ТОЛЬКО если пользователь ещё
    // ни разу не переключал валюту вручную — ручной выбор не трогаем.
    if (!isManualCurrency() && data.suggested_currency !== currency) {
      currency = data.suggested_currency;
      persistCurrency(currency, false);
    }
    patchMoneyState({
      currency,
      rate: data.rate_kgs_to_rub,
      usdRate: data.rate_kgs_to_usd,
      cryptoEnabled: data.crypto_enabled,
      kgsMethods: data.kgs_methods ?? [],
      rateReady: true,
    });
    await refreshCreditValue();
  })();
  // После покупки баланс перечитывается этим событием — цена тарифа могла смениться.
  window.addEventListener("balance:refresh", () => void refreshCreditValue());
  // Вход и выход в другой вкладке или после возврата со страницы оплаты.
  const onFocus = () => {
    if (document.visibilityState === "hidden") return;
    if ((getToken("access") || "") !== creditValueFor) void refreshCreditValue();
  };
  window.addEventListener("focus", onFocus);
  document.addEventListener("visibilitychange", onFocus);
  subscribeKgsMethods((methods) => patchMoneyState({ kgsMethods: methods }));
}

/** Выбрать валюту показа (вручную) — для всей вкладки и следующих визитов. */
export function setDisplayCurrency(code: Currency) {
  persistCurrency(code, true);
  patchMoneyState({ currency: code });
  saveDisplayCurrency(code);
}

/** Общее состояние валюты, курсов и цены кредита. */
export function useMoneyState(): MoneyState {
  return useSyncExternalStore(subscribeMoney, getMoneySnapshot, getMoneyServerSnapshot);
}

export function useCurrency() {
  const { currency, rate, usdRate, cryptoEnabled, kgsMethods, rateReady } = useMoneyState();

  const setCurrency = useCallback((code: Currency) => setDisplayCurrency(code), []);

  const convert = useCallback(
    (priceKgs: number) => convertFromKgs(priceKgs, currency, rate, usdRate),
    [currency, rate, usdRate]
  );

  /** Цена с подписью валюты — «1 900 сом», «1 805 ₽», «$21.66». */
  const format = useCallback(
    (priceKgs: number, somLabel?: string) =>
      formatPrice(convertFromKgs(priceKgs, currency, rate, usdRate), currency, somLabel),
    [currency, rate, usdRate]
  );

  return { currency, setCurrency, rate, usdRate, cryptoEnabled, kgsMethods, rateReady, convert, format };
}

/**
 * Только список способов оплаты в сомах — тем, кому валюта приходит сверху
 * пропсом (TokenPackages). Второй useCurrency() там завёл бы своё состояние
 * валюты рядом с родительским; запрос при этом общий, из того же кэша вкладки.
 */
export function useKgsMethods(): KgsMethod[] {
  const [kgsMethods, setKgsMethods] = useState<KgsMethod[]>(cachedRate?.kgs_methods ?? []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const data = await fetchRateOnce();
      if (!cancelled) setKgsMethods(data.kgs_methods ?? []);
    })();
    const unsubscribe = subscribeKgsMethods(setKgsMethods);
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, []);

  return kgsMethods;
}
