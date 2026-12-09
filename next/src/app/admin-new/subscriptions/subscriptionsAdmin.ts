/**
 * «Подписки» в админке: контракт с сервером и чистая логика страницы
 * (core/subscriptions/views_manage.py, ТЗ Fara 08.12.2026, C2).
 *
 *   GET   manage/subscriptions/             режим, допущения расчёта, тарифы с экономикой
 *                                           по месяцу и году, цены примеров, сводка, последние
 *   PATCH manage/subscriptions/settings/    {mode?: off|staff|on, fee_pct?: 0…50}
 *   POST  manage/subscriptions/plans/       новый тариф
 *   PATCH manage/subscriptions/plans/<id>/  правка тарифа (удаления нет: на тарифе висят
 *                                           подписки — его выключают)
 *
 * Смотреть может любой сотрудник, включать продажу и менять цены — только главный
 * администратор: остальным сервер отвечает 403 {detail, code: "superuser_required"}.
 * Отказы — {detail} и рядом errors {поле: текст}.
 *
 * Формулы превью повторяют серверные (subscriptions/economics.py и
 * models.credits_per_days): пока администратор набирает цену, он сразу видит
 * маржу при полном использовании нормы. Окончательные цифры — с сервера после
 * сохранения. Модуль без React и сети — его проверяет subscriptionsAdmin.test.mjs.
 */
import { errorText as baseErrorText, isSuperuserRefusal } from "../creative/creativeAdmin";

export { isSuperuserRefusal };

export const OVERVIEW_PATH = "manage/subscriptions/";
export const SETTINGS_PATH = "manage/subscriptions/settings/";
export const PLANS_PATH = "manage/subscriptions/plans/";
export const planPath = (id: number): string => `${PLANS_PATH}${id}/`;

export const SUPERUSER_TEXT = "Продажу подписок и цены меняет только главный администратор.";
export const FEE_MIN = 0;
export const FEE_MAX = 50;
export const MAX_WEEKLY = 1_000_000;
export const MAX_PRICE = 999_999.99;
/** Маржа при полном использовании ниже этого — «тонко», жёлтым. */
export const THIN_MARGIN_PCT = 10;

export const PERIOD_DAYS = { month: 30, year: 365 } as const;
export type PeriodKey = keyof typeof PERIOD_DAYS;
export const PERIOD_KEYS: PeriodKey[] = ["month", "year"];
export const PERIOD_LABEL: Record<PeriodKey, string> = { month: "Месяц", year: "Год" };

/* ------------------------------------------------------------------ */
/* Типы                                                                */
/* ------------------------------------------------------------------ */

export type Mode = "off" | "staff" | "on";
export const MODES: Mode[] = ["off", "staff", "on"];
export const MODE_LABEL: Record<Mode, string> = {
  off: "Выключены",
  staff: "Только сотрудники",
  on: "Для всех",
};
export const MODE_HINT: Record<Mode, string> = {
  off: "Тарифов не видно нигде. Уже оплаченные подписки работают до конца срока, недели продолжают начисляться.",
  staff: "Тарифы на /pricing видят и могут оплатить только сотрудники — проверка перед запуском.",
  on: "Тарифы на /pricing видят все, оплатить может любой вошедший.",
};

export type AdminPlan = {
  id: number;
  code: string;
  name: string;
  nameEn: string;
  nameKg: string;
  description: string;
  descriptionEn: string;
  descriptionKg: string;
  weeklyCredits: number;
  /** "990.00" или null — периода нет */
  priceMonth: string | null;
  priceYear: string | null;
  currency: string;
  isActive: boolean;
  featured: boolean;
  sortOrder: number;
  /** действующих подписок на тарифе сейчас */
  subscribers: number;
};

export type ThinModel = { id: number; name: string; markupPct: string; marginPct: string };

export type PeriodEcon = {
  price: string;
  pricePerMonth: string;
  credits: number;
  pricePerCredit: string;
  vsPackagesPct: string;
  costAtFullUse: string;
  netRevenue: string;
  profitAtFullUse: string;
  marginPct: string;
  safeMarkupPct: number;
  thinModels: ThinModel[];
};

export type Assumptions = {
  markupPct: string;
  creditKgs: string;
  kgsPerUsd: string;
  openrouterFeePct: string;
  feePct: string;
  costPerCreditKgs: string;
};

export type PlanEcon = Partial<Record<PeriodKey, PeriodEcon>>;

export type Economics =
  | { available: false }
  | { available: true; assumptions: Assumptions; plans: Record<number, PlanEcon> };

export type Unit = {
  kind: "video" | "image" | "text";
  model: string;
  resolution: string;
  seconds: number;
  credits: number;
};

/** Основа «До X …» на карточке сайта (Fara 09.12): кредитов за единицу у эталонной модели. */
export type ReachUnit = { kind: "video" | "image" | "text"; model: string; credits: number };

export type RecentSub = {
  id: number;
  userId: number;
  email: string;
  plan: string;
  period: PeriodKey;
  weeklyCredits: number;
  price: string;
  /** валюта оплаты: рубли (ЮKassa) записаны в рублях — без неё 1 300 ₽ читались бы как сомы */
  currency: "KGS" | "RUB";
  status: string;
  startsAt: string;
  endsAt: string;
  live: boolean;
};

export type Overview = {
  mode: Mode;
  settingsMode: Mode;
  /** Сервер сказал, может ли этот сотрудник менять; null — не сказал (узнаем по 403). */
  canEdit: boolean | null;
  feePct: string;
  plans: AdminPlan[];
  economics: Economics;
  units: Unit[];
  reach: ReachUnit[];
  stats: { live: number; charges30d: number; revenue30d: string };
  recent: RecentSub[];
};

/* ------------------------------------------------------------------ */
/* Разбор ответа                                                       */
/* ------------------------------------------------------------------ */

type Row = Record<string, unknown>;
const isRow = (v: unknown): v is Row => typeof v === "object" && v !== null && !Array.isArray(v);
const rows = (v: unknown): Row[] => (Array.isArray(v) ? v.filter(isRow) : []);
const text = (v: unknown): string => (typeof v === "string" ? v.trim() : "");
const int = (v: unknown, fallback = 0): number =>
  typeof v === "number" && Number.isFinite(v) ? Math.trunc(v) : fallback;
/** Decimal строкой ("990.00", "19.8") — как отдаёт сервер; число тоже принимаем. */
const dec = (v: unknown): string | null => {
  if (typeof v === "number" && Number.isFinite(v)) return String(v);
  const s = text(v);
  return s !== "" && Number.isFinite(Number(s)) ? s : null;
};
const mode = (v: unknown): Mode | null => (MODES as unknown[]).includes(v) ? (v as Mode) : null;
const period = (v: unknown): PeriodKey | null => (v === "month" || v === "year" ? v : null);

function parsePlan(r: Row): AdminPlan | null {
  const id = int(r.id, -1);
  const name = text(r.name);
  if (id <= 0 || !name) return null;
  return {
    id,
    code: text(r.code),
    name,
    nameEn: text(r.name_en),
    nameKg: text(r.name_kg),
    description: text(r.description),
    descriptionEn: text(r.description_en),
    descriptionKg: text(r.description_kg),
    weeklyCredits: Math.max(0, int(r.weekly_credits)),
    priceMonth: dec(r.price_month),
    priceYear: dec(r.price_year),
    currency: text(r.currency) || "KGS",
    isActive: r.is_active === true,
    featured: r.featured === true,
    sortOrder: int(r.sort_order),
    subscribers: Math.max(0, int(r.subscribers)),
  };
}

function parsePeriodEcon(v: unknown): PeriodEcon | null {
  if (!isRow(v)) return null;
  const price = dec(v.price);
  const credits = int(v.credits);
  if (price === null || credits <= 0) return null;
  return {
    price,
    pricePerMonth: dec(v.price_per_month) ?? "0",
    credits,
    pricePerCredit: dec(v.price_per_credit) ?? "0",
    vsPackagesPct: dec(v.vs_packages_pct) ?? "0",
    costAtFullUse: dec(v.cost_at_full_use) ?? "0",
    netRevenue: dec(v.net_revenue) ?? "0",
    profitAtFullUse: dec(v.profit_at_full_use) ?? "0",
    marginPct: dec(v.margin_at_full_use_pct) ?? "0",
    safeMarkupPct: Math.max(0, int(v.safe_markup_pct)),
    thinModels: rows(v.thin_models)
      .map((m) => ({
        id: int(m.id),
        name: text(m.name),
        markupPct: dec(m.markup_pct) ?? "0",
        marginPct: dec(m.margin_pct) ?? "0",
      }))
      .filter((m) => m.name),
  };
}

function parseEconomics(v: unknown): Economics {
  if (!isRow(v) || v.available !== true || !isRow(v.assumptions)) return { available: false };
  const a = v.assumptions;
  const assumptions: Assumptions = {
    markupPct: dec(a.markup_pct) ?? "0",
    creditKgs: dec(a.credit_kgs) ?? "0",
    kgsPerUsd: dec(a.kgs_per_usd) ?? "0",
    openrouterFeePct: dec(a.openrouter_fee_pct) ?? "0",
    feePct: dec(a.fee_pct) ?? "0",
    costPerCreditKgs: dec(a.cost_per_credit_kgs) ?? "0",
  };
  const plans: Record<number, PlanEcon> = {};
  if (isRow(v.plans)) {
    for (const [key, value] of Object.entries(v.plans)) {
      const id = Number(key);
      if (!Number.isInteger(id) || !isRow(value)) continue;
      const econ: PlanEcon = {};
      for (const p of PERIOD_KEYS) {
        const row = parsePeriodEcon(value[p]);
        if (row) econ[p] = row;
      }
      plans[id] = econ;
    }
  }
  return { available: true, assumptions, plans };
}

function parseUnit(r: Row): Unit | null {
  const kind = r.kind === "video" || r.kind === "image" || r.kind === "text" ? r.kind : null;
  const credits = int(r.credits);
  const model = text(r.model);
  if (!kind || credits <= 0 || !model) return null;
  return { kind, model, resolution: text(r.resolution), seconds: Math.max(0, int(r.seconds)), credits };
}

function parseReach(r: Row): ReachUnit | null {
  const kind = r.kind === "video" || r.kind === "image" || r.kind === "text" ? r.kind : null;
  const credits = Number(r.credits);
  const model = text(r.model);
  if (!kind || !Number.isFinite(credits) || credits <= 0 || !model) return null;
  return { kind, model, credits };
}

function parseRecent(r: Row): RecentSub | null {
  const id = int(r.id, -1);
  const p = period(r.period);
  if (id <= 0 || !p) return null;
  return {
    id,
    userId: int(r.user_id),
    email: text(r.email),
    plan: text(r.plan),
    period: p,
    weeklyCredits: Math.max(0, int(r.weekly_credits)),
    price: dec(r.price) ?? "0",
    currency: text(r.currency).toUpperCase() === "RUB" ? "RUB" : "KGS",
    status: text(r.status),
    startsAt: text(r.starts_at),
    endsAt: text(r.ends_at),
    live: r.live === true,
  };
}

/** Ответ GET manage/subscriptions/ → Overview; непонятный ответ — null. */
export function parseOverview(data: unknown): Overview | null {
  if (!isRow(data)) return null;
  const current = mode(data.mode);
  if (!current || !Array.isArray(data.plans)) return null;
  const stats = isRow(data.stats) ? data.stats : {};
  return {
    mode: current,
    settingsMode: mode(data.settings_mode) ?? "off",
    canEdit: typeof data.can_edit === "boolean" ? data.can_edit : null,
    feePct: dec(data.fee_pct) ?? "5",
    plans: rows(data.plans)
      .map(parsePlan)
      .filter((p): p is AdminPlan => p !== null),
    economics: parseEconomics(data.economics),
    units: rows(data.examples)
      .map(parseUnit)
      .filter((u): u is Unit => u !== null),
    reach: rows(data.reach)
      .map(parseReach)
      .filter((u): u is ReachUnit => u !== null),
    stats: {
      live: Math.max(0, int(stats.live)),
      charges30d: Math.max(0, int(stats.charges_30d)),
      revenue30d: dec(stats.revenue_30d) ?? "0",
    },
    recent: rows(data.recent)
      .map(parseRecent)
      .filter((s): s is RecentSub => s !== null),
  };
}

/** Ответ PATCH settings/ → {mode, feePct}; непонятный — null. */
export function parseSettings(data: unknown): { mode: Mode; feePct: string } | null {
  if (!isRow(data)) return null;
  const m = mode(data.mode);
  const fee = dec(data.fee_pct);
  return m && fee !== null ? { mode: m, feePct: fee } : null;
}

/** Текст отказа сервера; отказ из-за роли — своими словами раздела. */
export function errorText(res: { status: number; data?: unknown }, fallback: string): string {
  if (isSuperuserRefusal(res)) return SUPERUSER_TEXT;
  return baseErrorText(res, fallback);
}

/** Ошибки полей из отказа {errors: {поле: текст}} — для подсветки формы. */
export function fieldErrors(data: unknown): Record<string, string> {
  if (!isRow(data) || !isRow(data.errors)) return {};
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(data.errors)) {
    const t = text(value);
    if (t) out[key] = t;
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* Черновик тарифа                                                     */
/* ------------------------------------------------------------------ */

/** Поля формы — как в теле запроса сервера (snake_case), значения — как набраны. */
export type PlanDraft = {
  name: string;
  name_en: string;
  name_kg: string;
  description: string;
  description_en: string;
  description_kg: string;
  code: string;
  weekly_credits: string;
  price_month: string;
  price_year: string;
  sort_order: string;
  is_active: boolean;
  featured: boolean;
};

export const TEXT_LIMITS = {
  name: 60,
  name_en: 60,
  name_kg: 60,
  description: 200,
  description_en: 200,
  description_kg: 200,
} as const;

/** Цена без копеек, если они нулевые: "990.00" → "990" — так её удобнее править. */
const priceDraft = (value: string | null): string => {
  if (value === null) return "";
  const n = Number(value);
  if (!Number.isFinite(n)) return value;
  return Number.isInteger(n) ? String(n) : n.toFixed(2);
};

export function draftOf(plan: AdminPlan | null, nextSort = 0): PlanDraft {
  if (!plan) {
    return {
      name: "",
      name_en: "",
      name_kg: "",
      description: "",
      description_en: "",
      description_kg: "",
      code: "",
      weekly_credits: "",
      price_month: "",
      price_year: "",
      sort_order: String(nextSort),
      // Новый тариф заводится выключенным: сначала цифры, потом продажа.
      is_active: false,
      featured: false,
    };
  }
  return {
    name: plan.name,
    name_en: plan.nameEn,
    name_kg: plan.nameKg,
    description: plan.description,
    description_en: plan.descriptionEn,
    description_kg: plan.descriptionKg,
    code: plan.code,
    weekly_credits: String(plan.weeklyCredits),
    price_month: priceDraft(plan.priceMonth),
    price_year: priceDraft(plan.priceYear),
    sort_order: String(plan.sortOrder),
    is_active: plan.isActive,
    featured: plan.featured,
  };
}

/** Набранное число: пробелы и запятая допустимы ("9 990,50"); пусто или мусор — null. */
export function typedNumber(raw: string): number | null {
  const s = raw.replace(/[\s  ]/g, "").replace(",", ".");
  if (s === "" || !/^\d+(\.\d+)?$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

const CODE_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;

/**
 * Проверка формы до отправки — те же правила, что у сервера (views_manage._apply),
 * чтобы отказ был виден у поля сразу. Сервер всё равно проверяет сам.
 */
export function validateDraft(d: PlanDraft, codesTaken: string[] = []): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const [field, limit] of Object.entries(TEXT_LIMITS)) {
    const value = d[field as keyof typeof TEXT_LIMITS].trim();
    if (value.length > limit) errors[field] = `Не длиннее ${limit} знаков.`;
  }
  if (!d.name.trim()) errors.name = "Название обязательно.";
  const code = d.code.trim().toLowerCase();
  if (!CODE_RE.test(code)) errors.code = "Код — латиница, цифры, «-» и «_», до 32 знаков.";
  else if (codesTaken.includes(code)) errors.code = "Такой код уже есть.";
  const weekly = typedNumber(d.weekly_credits);
  if (weekly === null || !Number.isInteger(weekly) || weekly < 1 || weekly > MAX_WEEKLY) {
    errors.weekly_credits = "Кредитов в неделю — целое число от 1.";
  }
  for (const field of ["price_month", "price_year"] as const) {
    if (d[field].trim() === "") continue;
    const price = typedNumber(d[field]);
    if (price === null || price <= 0 || price > MAX_PRICE) {
      errors[field] = "Цена — число больше нуля (пусто — периода нет).";
    }
  }
  if (!/^-?\d+$/.test(d.sort_order.trim())) errors.sort_order = "Порядок — целое число.";
  if (d.is_active && !errors.price_month && !errors.price_year && !d.price_month.trim() && !d.price_year.trim()) {
    errors.price_month = "У продаваемого тарифа нужна цена хотя бы за месяц или за год.";
  }
  return errors;
}

/** Тело запроса: новый тариф — все поля, правка — только изменённые. */
export function draftBody(d: PlanDraft, plan: AdminPlan | null): Record<string, unknown> {
  const price = (raw: string): string | null => {
    const n = typedNumber(raw);
    return n === null ? null : n.toFixed(2);
  };
  const full: Record<string, unknown> = {
    name: d.name.trim(),
    name_en: d.name_en.trim(),
    name_kg: d.name_kg.trim(),
    description: d.description.trim(),
    description_en: d.description_en.trim(),
    description_kg: d.description_kg.trim(),
    code: d.code.trim().toLowerCase(),
    weekly_credits: typedNumber(d.weekly_credits) ?? 0,
    price_month: d.price_month.trim() === "" ? null : price(d.price_month),
    price_year: d.price_year.trim() === "" ? null : price(d.price_year),
    sort_order: Number(d.sort_order.trim()) || 0,
    is_active: d.is_active,
    featured: d.featured,
  };
  if (!plan) return full;
  const before: Record<string, unknown> = {
    name: plan.name,
    name_en: plan.nameEn,
    name_kg: plan.nameKg,
    description: plan.description,
    description_en: plan.descriptionEn,
    description_kg: plan.descriptionKg,
    code: plan.code,
    weekly_credits: plan.weeklyCredits,
    price_month: plan.priceMonth === null ? null : Number(plan.priceMonth).toFixed(2),
    price_year: plan.priceYear === null ? null : Number(plan.priceYear).toFixed(2),
    sort_order: plan.sortOrder,
    is_active: plan.isActive,
    featured: plan.featured,
  };
  const out: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(full)) {
    if (value !== before[key]) out[key] = value;
  }
  return out;
}

/* ------------------------------------------------------------------ */
/* Превью экономики                                                    */
/* ------------------------------------------------------------------ */

/** Сколько кредитов нормы приходит за days дней (последняя неделя — пропорционально). */
export function creditsPerDays(weekly: number, days: number): number {
  const full = Math.floor(days / 7);
  const rest = days % 7;
  return weekly * full + (rest ? Math.ceil((weekly * rest) / 7) : 0);
}

export type PeriodPreview = {
  credits: number;
  pricePerCredit: number;
  /** на сколько % кредит дешевле самого выгодного пакета */
  vsPackagesPct: number;
  costAtFullUse: number;
  profitAtFullUse: number;
  marginPct: number;
  /** наценка модели, при которой норма, потраченная на неё целиком, не в минус */
  safeMarkupPct: number;
};

/**
 * Экономика периода по допущениям сервера — та же формула, что economics.period_economics:
 * выручка = цена − оплата и налоги; себестоимость = норма периода × себестоимость кредита
 * (общая наценка и комиссия OpenRouter уже в ней).
 */
export function previewPeriod(
  weekly: number,
  price: number,
  days: number,
  a: Assumptions,
  feePct: number = Number(a.feePct),
): PeriodPreview | null {
  const credits = creditsPerDays(weekly, days);
  const creditKgs = Number(a.creditKgs);
  const costPerCredit = Number(a.costPerCreditKgs);
  const orFee = Number(a.openrouterFeePct);
  if (!(credits > 0) || !(price > 0) || !(creditKgs > 0) || !(costPerCredit > 0)) return null;
  const perCredit = price / credits;
  const net = (price * (100 - feePct)) / 100;
  const cost = costPerCredit * credits;
  const need = (creditKgs * (100 + orFee)) / 100 / (net / credits);
  return {
    credits,
    pricePerCredit: perCredit,
    vsPackagesPct: (1 - perCredit / creditKgs) * 100,
    costAtFullUse: cost,
    profitAtFullUse: net - cost,
    marginPct: ((net - cost) / price) * 100,
    safeMarkupPct: Math.max(0, Math.ceil((need - 1) * 100 - 1e-9)),
  };
}

export type Tone = "accent" | "wait" | "fail";

/** Цвет маржи: убыток — красным, тонко — жёлтым, нормально — акцентом. */
export function marginTone(pct: number | string): Tone {
  const n = Number(pct);
  if (!Number.isFinite(n) || n < 0) return "fail";
  return n < THIN_MARGIN_PCT ? "wait" : "accent";
}

/** «≈ 10 × Seedance 2.0 · 720p · 5 с» — сколько таких генераций даёт неделя нормы. */
export function unitsPerWeek(weekly: number, units: Unit[]): { label: string; perWeek: number }[] {
  if (!(weekly > 0)) return [];
  return units
    .map((u) => ({ label: unitLabel(u), perWeek: Math.floor(weekly / u.credits) }))
    .filter((r) => r.perWeek >= 1);
}

const KIND_WORD: Record<Unit["kind"], string> = { video: "видео", image: "картинка", text: "ответ" };

const REACH_ORDER: ReachUnit["kind"][] = ["video", "image", "text"];
const REACH_WORDS: Record<ReachUnit["kind"], [string, string]> = {
  // «до 21 изображения», «до 25 изображений»: после «до» — родительный падеж.
  video: ["видео", "видео"],
  image: ["изображения", "изображений"],
  text: ["текстового запроса", "текстовых запросов"],
};

/** «До 82 видео · до 63 изображений · до 1 400 текстовых запросов» — как на карточке сайта. */
export function reachText(weekly: number, reach: ReachUnit[]): string {
  if (!(weekly > 0)) return "";
  const parts = REACH_ORDER.flatMap((kind) => {
    const unit = reach.find((u) => u.kind === kind);
    if (!unit) return [];
    const count = Math.floor(weekly / unit.credits);
    if (count < 1) return [];
    const [one, many] = REACH_WORDS[kind];
    const word = count % 10 === 1 && count % 100 !== 11 ? one : many;
    return [`до ${num(count)} ${word}`];
  });
  return parts.join(" · ");
}

export function unitLabel(u: Unit): string {
  const parts = [`${KIND_WORD[u.kind]} ${u.model}`];
  if (u.resolution) parts.push(u.resolution);
  if (u.seconds) parts.push(`${u.seconds} с`);
  return `${parts.join(" · ")} (${u.credits} кр)`;
}

/* ------------------------------------------------------------------ */
/* Формат                                                              */
/* ------------------------------------------------------------------ */

const RU = "ru-RU";

/** Число по-русски, минус — типографский (−74, а не -74); «−0» не бывает. */
function signed(n: number, digits: number): string {
  const body = Math.abs(n).toLocaleString(RU, { minimumFractionDigits: digits, maximumFractionDigits: digits });
  const zero = Number(Math.abs(n).toFixed(digits)) === 0;
  return `${n < 0 && !zero ? "−" : ""}${body}`;
}

/** Сомы: по умолчанию без копеек. "9990.00" → "9 990 сом", -74 → "−74 сом". */
export function som(value: string | number, digits = 0): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${signed(n, digits)} сом`;
}

/** Сумма оплаты в её валюте: «990 сом», «1 089 ₽», «465,50 ₽» (копейки рубля не теряем). */
export function money(value: string | number, currency: "KGS" | "RUB" = "KGS"): string {
  if (currency !== "RUB") return som(value);
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${signed(n, Number.isInteger(Math.round(n * 100) / 100) ? 0 : 2)} ₽`;
}

export function num(value: string | number, digits = 0): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return signed(n, digits);
}

/** Процент: −21,3 %. */
export function pct(value: string | number, digits = 1): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return `${signed(n, digits)} %`;
}

export const STATUS_LABEL: Record<string, string> = {
  active: "Действует",
  refunded: "Деньги возвращены",
  cancelled: "Отменена",
};

/** Подпись статуса строки: действующая сейчас / оплачена следом / закончилась. */
export function subState(s: RecentSub, now: number = Date.now()): { label: string; tone: Tone | "muted" } {
  if (s.status !== "active") return { label: STATUS_LABEL[s.status] ?? s.status, tone: "fail" };
  if (s.live) return { label: "Действует", tone: "accent" };
  const starts = Date.parse(s.startsAt);
  if (Number.isFinite(starts) && starts > now) return { label: "Оплачена следом", tone: "wait" };
  return { label: "Закончилась", tone: "muted" };
}
