/**
 * Подписки EsAI (ТЗ Fara 08.12.2026, C2): недельная норма кредитов на месяц или на год.
 *
 * Сервер — core/subscriptions (views.py): GET /api/subscriptions/ отдаёт тарифы
 * (если продажа открыта этому человеку) и его подписку; POST checkout/ — ссылку на
 * страницу оплаты FreedomPay. Здесь — типы ответа и чистые помощники витрины,
 * которые проверяются без браузера (subscriptions.test.mjs).
 */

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
  examples: SubExample[];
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
