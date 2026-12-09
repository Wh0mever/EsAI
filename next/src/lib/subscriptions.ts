/**
 * Подписки EsAI (ТЗ Fara 08.12.2026, C2): недельная норма кредитов на месяц или на год.
 *
 * Сервер — core/subscriptions (views.py): GET /api/subscriptions/ отдаёт тарифы
 * (если продажа открыта этому человеку) и его подписку; POST checkout/ — ссылку на
 * страницу оплаты (FreedomPay в сомах, ЮKassa в рублях) или счёт единого QR (GoPay).
 * Здесь — типы ответа и чистые помощники витрины, которые проверяются без браузера
 * (subscriptions.test.mjs).
 */

import { convertFromKgs, rubText } from "./currency";

export type SubPeriodKey = "month" | "year";

export type SubPeriod = {
  /** цена периода, сом (строка с копейками: "990.00") */
  price: string;
  /** сколько кредитов нормы придёт за период, если тратить каждую неделю */
  credits: number;
  /** цена в пересчёте на месяц (30 дней), целые сомы */
  price_per_month: string;
  /** на сколько процентов кредит дешевле, чем в самом выгодном пакете */
  vs_packages_pct?: number;
  /** цена периода в рублях — сервер считает её тем же курсом и округлением, что и оплата
   *  через ЮKassa; нет, если курс не задан */
  price_rub?: string;
  /** то же в пересчёте на месяц, целые рубли */
  price_per_month_rub?: string;
};

export type SubExample = {
  kind: "video" | "image" | "text";
  model: string;
  resolution: string;
  seconds: number;
  /** цена одной такой генерации в кредитах */
  credits: number;
  per_week: number;
  per_month: number;
};

/** «До X видео / изображений / текстовых запросов» в неделю (Fara 09.12): максимум, который
 *  даёт недельный лимит на одной, самой доступной эталонной модели — как у пакетов кредитов. */
export type SubReachKind = "video" | "image" | "text";
export type SubReach = Partial<Record<SubReachKind, { count: number; unit_model_name: string }>>;
export const SUB_REACH_ORDER: SubReachKind[] = ["video", "image", "text"];

/** Строки «До X …» карточки по порядку: видео, изображения, текст; без нулей и пропусков. */
export function reachRows(reach: SubReach | undefined | null): { kind: SubReachKind; count: number }[] {
  if (!reach) return [];
  return SUB_REACH_ORDER.flatMap((kind) => {
    const count = reach[kind]?.count;
    return typeof count === "number" && Number.isFinite(count) && count >= 1 ? [{ kind, count: Math.floor(count) }] : [];
  });
}

export type SubPlan = {
  id: number;
  code: string;
  name: string;
  name_en: string;
  name_kg: string;
  description: string;
  description_en: string;
  description_kg: string;
  weekly_credits: number;
  monthly_credits: number;
  featured: boolean;
  currency: string;
  periods: Partial<Record<SubPeriodKey, SubPeriod>>;
  /** прежние примеры «≈ N видео Seedance 2.0 · 720p» — на витрине больше не показываются (Fara 09.12) */
  examples: SubExample[];
  reach?: SubReach;
};

export type SubPlanRef = { id: number; code: string; name: string; name_en: string; name_kg: string };

export type SubWeek = { index: number; credits: number; left: number; ends_at: string };

export type SubNext = {
  plan: SubPlanRef;
  period: SubPeriodKey;
  weekly_credits: number;
  starts_at: string;
  ends_at: string;
};

export type SubCurrent = {
  /** false — своя подписка ещё не началась (оплачена следом), см. next */
  active: boolean;
  id?: number;
  plan?: SubPlanRef;
  period?: SubPeriodKey;
  weekly_credits?: number;
  starts_at?: string;
  ends_at?: string;
  week?: SubWeek | null;
  next?: SubNext;
};

export type SubsResponse = {
  visible: boolean;
  can_buy: boolean;
  /** продажа открыта только сотрудникам — витрину видят они одни */
  staff_preview: boolean;
  plans: SubPlan[];
  current: SubCurrent | null;
};

type Named = { name: string; name_en?: string; name_kg?: string };
type Described = { description: string; description_en?: string; description_kg?: string };

/** Название на языке страницы; перевода нет — русское. */
export function pickName(item: Named, lang: string): string {
  if (lang === "en" && item.name_en) return item.name_en;
  if (lang === "kg" && item.name_kg) return item.name_kg;
  return item.name;
}

export function pickDescription(item: Described, lang: string): string {
  if (lang === "en" && item.description_en) return item.description_en;
  if (lang === "kg" && item.description_kg) return item.description_kg;
  return item.description || "";
}

export function periodsOf(plan: SubPlan): SubPeriodKey[] {
  return (["month", "year"] as SubPeriodKey[]).filter((p) => Boolean(plan.periods[p]));
}

/** На сколько процентов год дешевле двенадцати месяцев; null — нет выгоды или периода. */
export function yearSavingPct(plan: SubPlan): number | null {
  const month = Number(plan.periods.month?.price);
  const year = Number(plan.periods.year?.price);
  if (!(month > 0) || !(year > 0)) return null;
  const pct = Math.round((1 - year / (12 * month)) * 100);
  return pct > 0 ? pct : null;
}

/** Самая большая выгода года среди тарифов — для подписи на переключателе. */
export function bestYearSaving(plans: SubPlan[]): number | null {
  const all = plans.map(yearSavingPct).filter((v): v is number => v !== null);
  return all.length ? Math.max(...all) : null;
}

/**
 * Что можно сделать с тарифом при текущей подписке.
 *  - "buy"     — подписки нет: оформить;
 *  - "renew"   — тот же тариф и период: продлить (срок прибавится);
 *  - "blocked" — действует другой тариф или период: сменить можно после её конца (until).
 * Считается от подписки, которая закончится последней: оплаченной следом, если она есть.
 */
export function planAction(
  current: SubCurrent | null,
  plan: { id: number },
  period: SubPeriodKey,
): { kind: "buy" | "renew" | "blocked"; until?: string } {
  if (!current) return { kind: "buy" };
  const last = current.next
    ? { planId: current.next.plan.id, period: current.next.period, ends: current.next.ends_at }
    : current.plan
      ? { planId: current.plan.id, period: current.period, ends: current.ends_at }
      : null;
  if (!last) return { kind: "buy" };
  if (last.planId === plan.id && last.period === period) return { kind: "renew" };
  return { kind: "blocked", until: last.ends };
}

/** Доля нормы недели, которая ещё осталась: 0…1. */
export function weekLeftShare(week: SubWeek | null | undefined): number {
  if (!week || !(week.credits > 0)) return 0;
  return Math.min(1, Math.max(0, week.left / week.credits));
}

/** Дата для людей: 15.12.2026 (en — тот же порядок, без путаницы месяца и дня). */
export function shortDate(iso: string | undefined | null, lang: string): string {
  if (!iso) return "";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString(lang === "en" ? "en-GB" : "ru-RU", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

/** Сомы без копеек и с пробелами: "9990.00" → "9 990". */
export function somAmount(value: string | number): string {
  const n = Math.round(Number(value) || 0);
  return n.toLocaleString("ru-RU");
}

/**
 * Цена в рублях из цены в сомах по курсу витрины: "990.00", 1.1 → "1 089"; 0.95 → "940,50".
 * Та же арифметика, что у сервера (subscriptions/checkout.py: до копеек) и у пакетов
 * (lib/currency.convertFromKgs) — на карточке ровно та сумма, что спишет ЮKassa.
 */
export function rubAmount(kgs: string | number, rate: number): string {
  const r = Number(rate);
  if (!(Number.isFinite(r) && r > 0)) return "";
  return rubText(convertFromKgs(Number(kgs) || 0, "RUB", r));
}

/** Каким путём платить за подписку. */
export type SubPayRoute = "rub" | "choose" | "plain";

/**
 * Рубли — ЮKassa; сомы — окно выбора способа (единый QR, банк, карта), если выбор есть;
 * выбора нет — сразу страница FreedomPay, как было. Крипты у подписки нет: валюта
 * «крипта» платит в сомах.
 */
export function subPayRoute(currency: string, kgsMethodCount: number): SubPayRoute {
  if (currency === "RUB") return "rub";
  return kgsMethodCount > 0 ? "choose" : "plain";
}
