"use client";

import { useMemo, useState, type ReactNode } from "react";
import {
  FiAlertTriangle,
  FiBarChart2,
  FiEdit2,
  FiList,
  FiLock,
  FiPercent,
  FiPlus,
  FiRepeat,
  FiToggleRight,
} from "react-icons/fi";
import { Badge, CARD, INPUT, INPUT_LG, Switch, btn, chip } from "../vstudio-showcase/parts";
import Dialog from "../studio-scenes/Dialog";
import {
  FEE_MAX,
  FEE_MIN,
  MODES,
  MODE_HINT,
  MODE_LABEL,
  PERIOD_DAYS,
  PERIOD_KEYS,
  PERIOD_LABEL,
  SUPERUSER_TEXT,
  TEXT_LIMITS,
  draftBody,
  draftOf,
  marginTone,
  money,
  num,
  pct,
  previewPeriod,
  reachText,
  som,
  subState,
  typedNumber,
  unitsPerWeek,
  validateDraft,
  type AdminPlan,
  type Assumptions,
  type Economics,
  type Mode,
  type Overview,
  type PeriodEcon,
  type PlanDraft,
  type ReachUnit,
  type RecentSub,
  type Unit,
} from "./subscriptionsAdmin";

/** Ответ сохранения: ошибки полей — чтобы подсветить их в форме. */
export type SaveResult = { ok: true } | { ok: false; error: string; fields?: Record<string, string> };
type Save = (body: Record<string, unknown>, okText: string) => Promise<SaveResult>;

const ICON = "h-4 w-4 text-accent";

function CardHeader({ icon, title, children }: { icon: ReactNode; title: string; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-2">
        {icon}
        <h2 className="text-base font-semibold">{title}</h2>
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

function LockedNote() {
  return (
    <p className="mt-2 flex items-center gap-1.5 text-[11px] text-muted-2">
      <FiLock className="h-3 w-3" aria-hidden />
      {SUPERUSER_TEXT}
    </p>
  );
}

/** Строки одного периода, которые продаются себе в минус или «впритык». */
function riskyRows(plans: AdminPlan[], economics: Economics): string[] {
  if (!economics.available) return [];
  const out: string[] = [];
  for (const plan of plans) {
    if (!plan.isActive) continue;
    for (const p of PERIOD_KEYS) {
      const row = economics.plans[plan.id]?.[p];
      if (row && Number(row.marginPct) < 0) out.push(`${plan.name} · ${PERIOD_LABEL[p].toLowerCase()}`);
    }
  }
  return out;
}

/** Модели со своей низкой наценкой, на которых норма продаваемых тарифов уходит в минус. */
function thinModelNames(plans: AdminPlan[], economics: Economics): string[] {
  if (!economics.available) return [];
  const names = new Set<string>();
  for (const plan of plans) {
    if (!plan.isActive) continue;
    for (const p of PERIOD_KEYS) {
      for (const m of economics.plans[plan.id]?.[p]?.thinModels ?? []) {
        if (Number(m.marginPct) < 0) names.add(m.name);
      }
    }
  }
  return [...names];
}

/* ------------------------------------------------------------------ */
/* Режим                                                               */
/* ------------------------------------------------------------------ */

/**
 * Кому видны и продаются тарифы. Выбор спрашивает подтверждение: «Для всех»
 * открывает оплату картой каждому — случайный клик не должен этого сделать.
 */
export function ModeCard({ overview, canEdit, onSave }: { overview: Overview; canEdit: boolean; onSave: Save }) {
  const [target, setTarget] = useState<Mode | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selling = overview.plans.filter((p) => p.isActive && (p.priceMonth || p.priceYear));
  const risky = riskyRows(overview.plans, overview.economics);
  const thin = thinModelNames(overview.plans, overview.economics);

  const confirm = async () => {
    if (target === null) return;
    setBusy(true);
    setError(null);
    const res = await onSave({ mode: target }, `Подписки: ${MODE_LABEL[target].toLowerCase()}`);
    setBusy(false);
    if (res.ok) setTarget(null);
    else setError(res.error);
  };

  return (
    <section className={`${CARD} p-5`}>
      <CardHeader icon={<FiToggleRight className={ICON} aria-hidden />} title="Кому видны тарифы" />
      <p className="mt-1 text-xs text-muted-2">
        Сейчас: <span className="font-medium text-foreground">{MODE_LABEL[overview.mode]}</span> · в окружении сервера
        (SUBSCRIPTIONS_MODE): {MODE_LABEL[overview.settingsMode].toLowerCase()}
        {overview.mode !== overview.settingsMode ? " · задано здесь" : ""}.
      </p>
      <div role="radiogroup" aria-label="Режим подписок" className="mt-4 flex flex-wrap gap-2">
        {MODES.map((m) => (
          <button
            key={m}
            type="button"
            role="radio"
            aria-checked={overview.mode === m}
            title={MODE_HINT[m]}
            disabled={!canEdit}
            onClick={() => {
              if (m === overview.mode) return;
              setError(null);
              setTarget(m);
            }}
            className={`${chip(overview.mode === m)} min-h-9 disabled:cursor-not-allowed disabled:opacity-60`}
          >
            {MODE_LABEL[m]}
          </button>
        ))}
      </div>
      <p className="mt-2 text-[11px] text-muted-2">{MODE_HINT[overview.mode]}</p>
      {!canEdit && <LockedNote />}

      {target !== null && (
        <Dialog
          title={`Подписки: ${MODE_LABEL[target].toLowerCase()}?`}
          busy={busy}
          onClose={() => setTarget(null)}
          onSubmit={() => void confirm()}
          error={error}
          footer={
            <>
              <button type="button" onClick={() => setTarget(null)} disabled={busy} className={btn("plain", "lg")}>
                Отмена
              </button>
              <button type="submit" disabled={busy} className={btn("primary", "lg")}>
                {busy ? "Сохраняю…" : "Переключить"}
              </button>
            </>
          }
        >
          <ul className="list-disc space-y-1.5 pl-5 text-sm text-muted">
            <li>
              Было: <span className="text-foreground">{MODE_LABEL[overview.mode]}</span>, станет:{" "}
              <span className="text-foreground">{MODE_LABEL[target]}</span>.
            </li>
            <li>{MODE_HINT[target]}</li>
            {target !== "off" && selling.length === 0 && (
              <li className="text-status-fail">
                Ни один тариф не продаётся (нет включённого тарифа с ценой) — витрина останется пустой.
              </li>
            )}
            {target !== "off" && risky.length > 0 && (
              <li className="text-status-fail">
                В минусе при полном использовании нормы: {risky.join(", ")}. Проверьте цены ниже.
              </li>
            )}
            {target !== "off" && thin.length > 0 && (
              <li className="text-status-wait">
                Если всю норму тратить только на {thin.map((n) => `«${n}»`).join(", ")}, часть тарифов уйдёт в минус: у{" "}
                {thin.length > 1 ? "этих моделей" : "этой модели"} своя наценка ниже нужной. Подробности — в тарифах ниже.
              </li>
            )}
            {target === "on" && (
              <li>
                На главной и в подсказках сайта ещё есть фразы «без подписок» — их стоит поправить вместе с запуском.
              </li>
            )}
            {target === "off" && (
              <li>Оплаченные подписки не отменяются: недели нормы начисляются до конца их срока.</li>
            )}
            <li>Сервер подхватывает режим в течение ~30 секунд. Вернуть можно в любой момент.</li>
          </ul>
        </Dialog>
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Допущения расчёта                                                   */
/* ------------------------------------------------------------------ */

function Fact({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-xl border border-border bg-surface-2 px-3 py-2" title={hint}>
      <div className="text-[11px] text-muted-2">{label}</div>
      <div className="mt-0.5 text-sm font-medium tabular-nums">{value}</div>
    </div>
  );
}

/**
 * Из чего считается маржа: себестоимость кредита по живым ценам и доля, которую
 * съедают оплата и налоги (её администратор задаёт сам — у него договор с банком).
 */
export function AssumptionsCard({
  overview,
  canEdit,
  onSave,
}: {
  overview: Overview;
  canEdit: boolean;
  onSave: Save;
}) {
  const [fee, setFee] = useState(overview.feePct);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const econ = overview.economics;

  const typed = typedNumber(fee);
  const feeValid = typed !== null && typed >= FEE_MIN && typed <= FEE_MAX;
  const changed = feeValid && typed !== Number(overview.feePct);

  const save = async () => {
    if (!feeValid || !changed) return;
    setBusy(true);
    setError(null);
    const res = await onSave({ fee_pct: String(typed) }, `Оплата и налоги: ${pct(typed ?? 0)}`);
    setBusy(false);
    if (!res.ok) setError(res.error);
  };

  return (
    <section className={`${CARD} p-5`}>
      <CardHeader icon={<FiPercent className={ICON} aria-hidden />} title="Из чего считается маржа" />
      <p className="mt-1 max-w-3xl text-xs text-muted-2">
        Худший случай для нас — подписчик тратит всю недельную норму. Себестоимость кредита берётся по живым ценам
        (как у пакетов и «точки безубыточности» акций), выручка — цена минус оплата и налоги.
      </p>
      {econ.available ? (
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <Fact label="Общая наценка" value={pct(econ.assumptions.markupPct, 0)} hint="Из «Цен и наценки» моделей" />
          <Fact
            label="Кредит в пакетах"
            value={som(econ.assumptions.creditKgs, 4)}
            hint="Самый дешёвый кредит среди пакетов"
          />
          <Fact label="Курс" value={`${num(econ.assumptions.kgsPerUsd, 2)} сом/$`} />
          <Fact
            label="Комиссия OpenRouter"
            value={pct(econ.assumptions.openrouterFeePct)}
            hint="Пополнение баланса OpenRouter картой"
          />
          <Fact
            label="Себестоимость кредита"
            value={som(econ.assumptions.costPerCreditKgs, 4)}
            hint="Сколько стоит нам один потраченный кредит при общей наценке"
          />
          <Fact label="Оплата и налоги" value={pct(econ.assumptions.feePct)} />
        </div>
      ) : (
        <p role="alert" className="mt-4 text-sm text-status-wait">
          Экономика не посчитана: нет пакета кредитов с ценой или курса доллара. Цены тарифов можно править, маржу
          покажем, когда появятся пакеты.
        </p>
      )}
      <form
        className="mt-4"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <label htmlFor="subs-fee" className="text-xs text-muted">
          Оплата и налоги, % от цены — комиссия эквайринга и налог с выручки
        </label>
        <div className="mt-1 flex flex-wrap items-center gap-2">
          <input
            id="subs-fee"
            inputMode="decimal"
            value={fee}
            onChange={(e) => setFee(e.target.value)}
            disabled={!canEdit || busy}
            aria-invalid={!feeValid}
            className={`${INPUT} w-24 tabular-nums`}
          />
          <button type="submit" disabled={!canEdit || busy || !changed} className={btn("primary")}>
            {busy ? "Сохраняю…" : "Сохранить"}
          </button>
          {!feeValid && <span className="text-xs text-status-fail">От {FEE_MIN} до {FEE_MAX} %.</span>}
          {error && (
            <span role="alert" className="text-xs text-status-fail">
              {error}
            </span>
          )}
        </div>
      </form>
      {!canEdit && <LockedNote />}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Тарифы                                                              */
/* ------------------------------------------------------------------ */

// Своя раскраска, а не Badge: «прибыльно» должно отличаться от «тонко» с первого взгляда,
// а акцент панели жёлтый — как и предупреждение.
const MARGIN_CLASS = {
  accent: "border-status-ok/40 bg-status-ok/10 text-status-ok",
  wait: "border-status-wait/40 bg-status-wait/10 text-status-wait",
  fail: "border-status-fail/40 bg-status-fail/10 text-status-fail",
} as const;

function MarginBadge({ value }: { value: string | number }) {
  const tone = marginTone(value);
  const title =
    tone === "fail"
      ? "При полном использовании нормы тариф в минусе"
      : tone === "wait"
        ? "Тонко: при полном использовании почти без прибыли"
        : "Прибыльно даже при полном использовании нормы";
  return (
    <span
      title={title}
      className={`inline-flex items-center whitespace-nowrap rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums ${MARGIN_CLASS[tone]}`}
    >
      {pct(value)}
    </span>
  );
}

// Без переноса внутри ячеек: на узком экране таблица прокручивается вбок,
// а не ломает «0,6806 сом» на две строки.
const TH = "whitespace-nowrap px-2 py-1.5 text-left text-[11px] font-medium text-muted-2";
const TD = "whitespace-nowrap px-2 py-1.5 tabular-nums";
const TD_TEXT = "whitespace-nowrap px-2 py-1.5";

function EconTable({ econ }: { econ: Partial<Record<"month" | "year", PeriodEcon>> }) {
  const periods = PERIOD_KEYS.filter((p) => econ[p]);
  if (!periods.length) return <p className="text-xs text-muted-2">Нет цены ни за месяц, ни за год.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] text-xs">
        <thead>
          <tr className="border-b border-border">
            <th className={TH}>Период</th>
            <th className={TH}>Цена</th>
            <th className={TH}>В месяц</th>
            <th className={TH}>Кредитов</th>
            <th className={TH} title="Цена одного кредита нормы">
              Кредит
            </th>
            <th className={TH} title="Насколько кредит дешевле самого выгодного пакета">
              Дешевле пакетов
            </th>
            <th className={TH} title="Себестоимость, если вся норма потрачена">
              Себестоимость 100 %
            </th>
            <th className={TH}>Прибыль 100 %</th>
            <th className={TH}>Маржа 100 %</th>
            <th
              className={TH}
              title="Наценка модели, при которой норма, потраченная целиком на неё, ещё не в минусе"
            >
              Мин. наценка модели
            </th>
          </tr>
        </thead>
        <tbody>
          {periods.map((p) => {
            const row = econ[p] as PeriodEcon;
            return (
              <tr key={p} className="border-b border-border/60 last:border-0">
                <td className={`${TD_TEXT} font-medium`}>{PERIOD_LABEL[p]}</td>
                <td className={TD}>{som(row.price)}</td>
                <td className={TD}>{som(row.pricePerMonth)}</td>
                <td className={TD}>{num(row.credits)}</td>
                <td className={TD}>{som(row.pricePerCredit, 4)}</td>
                <td className={TD}>{pct(row.vsPackagesPct)}</td>
                <td className={TD}>{som(row.costAtFullUse)}</td>
                <td className={`${TD} ${Number(row.profitAtFullUse) < 0 ? "text-status-fail" : ""}`}>
                  {som(row.profitAtFullUse)}
                </td>
                <td className={TD}>
                  <MarginBadge value={row.marginPct} />
                </td>
                <td className={TD}>{pct(row.safeMarkupPct, 0)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** Модели со своей наценкой ниже нужной: если вся норма уйдёт на них — минус. */
function ThinWarning({ econ }: { econ: Partial<Record<"month" | "year", PeriodEcon>> }) {
  const lines: string[] = [];
  for (const p of PERIOD_KEYS) {
    const row = econ[p];
    if (!row) continue;
    for (const m of row.thinModels) {
      if (Number(m.marginPct) >= 0) continue;
      lines.push(
        `${PERIOD_LABEL[p]}: если вся норма уйдёт на «${m.name}» (наценка ${pct(m.markupPct, 0)}), маржа ${pct(
          m.marginPct,
        )} — поднимите наценку модели до ${pct(row.safeMarkupPct, 0)} и выше.`,
      );
    }
  }
  if (!lines.length) return null;
  return (
    <div className="mt-3 rounded-xl border border-status-wait/40 bg-status-wait/10 px-3 py-2 text-xs text-status-wait">
      <div className="flex items-center gap-1.5 font-medium">
        <FiAlertTriangle className="h-3.5 w-3.5" aria-hidden />
        Модели с низкой своей наценкой
      </div>
      <ul className="mt-1 list-disc space-y-0.5 pl-5">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </div>
  );
}

/** «1 подписчик», «3 подписчика», «11 подписчиков», «21 подписчик». */
function subscribersText(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  const word =
    mod10 === 1 && mod100 !== 11
      ? "подписчик"
      : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)
        ? "подписчика"
        : "подписчиков";
  return `${n.toLocaleString("ru-RU")} ${word}`;
}

function PlanItem({
  plan,
  overview,
  canEdit,
  onEdit,
}: {
  plan: AdminPlan;
  overview: Overview;
  canEdit: boolean;
  onEdit: () => void;
}) {
  const econ = overview.economics.available ? (overview.economics.plans[plan.id] ?? {}) : null;
  const perWeek = unitsPerWeek(plan.weeklyCredits, overview.units).slice(0, 4);
  const onSite = reachText(plan.weeklyCredits, overview.reach);
  return (
    <li className="rounded-xl border border-border bg-surface-2/40 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-semibold">{plan.name}</span>
            <span className="font-mono text-[11px] text-muted-2">{plan.code}</span>
            {plan.isActive ? <Badge tone="accent">Продаётся</Badge> : <Badge>Выключен</Badge>}
            {plan.featured && <Badge tone="wait">Выделен</Badge>}
            {plan.subscribers > 0 && (
              <Badge title="Действующих подписок сейчас">{subscribersText(plan.subscribers)}</Badge>
            )}
          </div>
          <div className="mt-1 text-xs text-muted">
            <span className="font-medium text-foreground tabular-nums">{num(plan.weeklyCredits)}</span> кредитов в
            неделю
            {plan.description ? ` · ${plan.description}` : ""}
          </div>
          {onSite && (
            <div className="mt-1 text-[11px] text-muted">
              На карточке сайта: <span className="font-medium text-foreground">{onSite}</span> в неделю
            </div>
          )}
          {perWeek.length > 0 && (
            <div className="mt-1 text-[11px] text-muted-2">
              В неделю: {perWeek.map((r) => `≈ ${num(r.perWeek)} × ${r.label}`).join(" · ")}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={onEdit}
          disabled={!canEdit}
          aria-label={`Изменить тариф «${plan.name}»`}
          className={`${btn("plain")} shrink-0`}
        >
          <FiEdit2 className="h-3.5 w-3.5" aria-hidden />
          Изменить
        </button>
      </div>
      {econ ? (
        <>
          <div className="mt-3">
            <EconTable econ={econ} />
          </div>
          <ThinWarning econ={econ} />
        </>
      ) : (
        <div className="mt-3 text-xs text-muted tabular-nums">
          {plan.priceMonth ? `Месяц: ${som(plan.priceMonth)}` : "Месяца нет"} ·{" "}
          {plan.priceYear ? `год: ${som(plan.priceYear)}` : "года нет"}
        </div>
      )}
    </li>
  );
}

type SavePlan = (planId: number | null, body: Record<string, unknown>, okText: string) => Promise<SaveResult>;

export function PlansCard({ overview, canEdit, onSave }: { overview: Overview; canEdit: boolean; onSave: SavePlan }) {
  // null — окно закрыто, "new" — новый тариф, число — правка тарифа.
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const plan = typeof editing === "number" ? (overview.plans.find((p) => p.id === editing) ?? null) : null;
  const nextSort = overview.plans.reduce((max, p) => Math.max(max, p.sortOrder), 0) + 10;

  return (
    <section className={`${CARD} p-5`}>
      <CardHeader icon={<FiRepeat className={ICON} aria-hidden />} title="Тарифы">
        <button type="button" onClick={() => setEditing("new")} disabled={!canEdit} className={btn("primary")}>
          <FiPlus className="h-3.5 w-3.5" aria-hidden />
          Новый тариф
        </button>
      </CardHeader>
      <p className="mt-1 max-w-3xl text-xs text-muted-2">
        Норма начисляется каждую неделю и сгорает в конце недели; тратится раньше купленных кредитов. Цены и нормы
        действующих подписок записаны в них и не меняются до конца срока — правка касается новых оплат. Удалять тарифы
        нельзя (на них висят подписки) — выключайте.
      </p>
      {overview.plans.length === 0 ? (
        <p className="mt-4 text-sm text-muted">Тарифов ещё нет.</p>
      ) : (
        <ul className="mt-4 space-y-3">
          {overview.plans.map((p) => (
            <PlanItem key={p.id} plan={p} overview={overview} canEdit={canEdit} onEdit={() => setEditing(p.id)} />
          ))}
        </ul>
      )}
      {!canEdit && <LockedNote />}

      {editing !== null && (editing === "new" || plan) && (
        <PlanDialog
          key={editing}
          plan={plan}
          nextSort={nextSort}
          codesTaken={overview.plans.filter((p) => p.id !== plan?.id).map((p) => p.code)}
          assumptions={overview.economics.available ? overview.economics.assumptions : null}
          units={overview.units}
          reach={overview.reach}
          onClose={() => setEditing(null)}
          onSave={async (body, okText) => {
            const res = await onSave(plan?.id ?? null, body, okText);
            if (res.ok) setEditing(null);
            return res;
          }}
        />
      )}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Окно тарифа                                                         */
/* ------------------------------------------------------------------ */

function Field({
  label,
  error,
  hint,
  children,
}: {
  label: string;
  error?: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="flex min-w-0 flex-col gap-1 text-xs text-muted">
      <span>{label}</span>
      {children}
      {error ? (
        <span className="text-status-fail">{error}</span>
      ) : hint ? (
        <span className="text-[11px] text-muted-2">{hint}</span>
      ) : null}
    </label>
  );
}

function PlanDialog({
  plan,
  nextSort,
  codesTaken,
  assumptions,
  units,
  reach,
  onClose,
  onSave,
}: {
  plan: AdminPlan | null;
  nextSort: number;
  codesTaken: string[];
  assumptions: Assumptions | null;
  units: Unit[];
  reach: ReachUnit[];
  onClose: () => void;
  onSave: (body: Record<string, unknown>, okText: string) => Promise<SaveResult>;
}) {
  const [draft, setDraft] = useState<PlanDraft>(() => draftOf(plan, nextSort));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [serverFields, setServerFields] = useState<Record<string, string>>({});
  // Ошибки полей показываем после первой попытки сохранить — не пока человек печатает.
  const [tried, setTried] = useState(false);

  const local = useMemo(() => validateDraft(draft, codesTaken), [draft, codesTaken]);
  const fields = tried ? { ...serverFields, ...local } : serverFields;
  const body = useMemo(() => draftBody(draft, plan), [draft, plan]);
  const unchanged = plan !== null && Object.keys(body).length === 0;

  const set = <K extends keyof PlanDraft>(key: K, value: PlanDraft[K]) => {
    setDraft((d) => ({ ...d, [key]: value }));
    setServerFields((f) => {
      if (!(key in f)) return f;
      const next = { ...f };
      delete next[key];
      return next;
    });
  };

  const weekly = typedNumber(draft.weekly_credits);
  const previews = PERIOD_KEYS.map((p) => {
    const raw = p === "month" ? draft.price_month : draft.price_year;
    const price = typedNumber(raw);
    return {
      period: p,
      preview:
        assumptions && weekly && price && Number.isInteger(weekly)
          ? previewPeriod(weekly, price, PERIOD_DAYS[p], assumptions)
          : null,
    };
  });
  const perWeek = weekly && Number.isInteger(weekly) ? unitsPerWeek(weekly, units) : [];
  const onSite = weekly && Number.isInteger(weekly) ? reachText(weekly, reach) : "";
  const monthPrice = typedNumber(draft.price_month);
  const yearPrice = typedNumber(draft.price_year);
  const yearSaving =
    monthPrice && yearPrice ? Math.round((1 - yearPrice / (12 * monthPrice)) * 100) : null;

  const submit = async () => {
    setTried(true);
    if (Object.keys(local).length) {
      setError("Проверьте поля, отмеченные красным.");
      return;
    }
    if (unchanged) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    const res = await onSave(body, plan ? `Тариф «${draft.name.trim()}» сохранён` : `Тариф «${draft.name.trim()}» добавлен`);
    setBusy(false);
    if (!res.ok) {
      setError(res.error);
      setServerFields(res.fields ?? {});
    }
  };

  const text = (key: keyof typeof TEXT_LIMITS, label: string, hint?: string) => (
    <Field label={label} error={fields[key]} hint={hint}>
      <input
        type="text"
        value={draft[key]}
        maxLength={TEXT_LIMITS[key]}
        onChange={(e) => set(key, e.target.value)}
        disabled={busy}
        aria-invalid={Boolean(fields[key])}
        className={INPUT_LG}
      />
    </Field>
  );

  const number = (key: "weekly_credits" | "price_month" | "price_year" | "sort_order", label: string, hint?: string) => (
    <Field label={label} error={fields[key]} hint={hint}>
      <input
        inputMode={key === "price_month" || key === "price_year" ? "decimal" : "numeric"}
        value={draft[key]}
        onChange={(e) => set(key, e.target.value)}
        disabled={busy}
        aria-invalid={Boolean(fields[key])}
        className={`${INPUT_LG} tabular-nums`}
      />
    </Field>
  );

  return (
    <Dialog
      wide
      title={plan ? `Тариф «${plan.name}»` : "Новый тариф"}
      subtitle={
        plan && plan.subscribers > 0
          ? `Действующих подписок: ${plan.subscribers}. Их цена и норма не изменятся до конца срока; продление с новой нормой начнётся после текущего срока.`
          : plan
            ? undefined
            : "Новый тариф заводится выключенным: проверьте маржу ниже и включите продажу, когда цифры устроят."
      }
      busy={busy}
      onClose={onClose}
      onSubmit={() => void submit()}
      error={error}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy} className={btn("plain", "lg")}>
            Отмена
          </button>
          <button type="submit" disabled={busy || unchanged} className={btn("primary", "lg")}>
            {busy ? "Сохраняю…" : plan ? "Сохранить" : "Добавить"}
          </button>
        </>
      }
    >
      <fieldset className="grid gap-3 sm:grid-cols-3">
        <legend className="mb-2 text-xs font-medium text-foreground">Название на витрине</legend>
        {text("name", "Русский *")}
        {text("name_en", "English", "Пусто — покажем русское")}
        {text("name_kg", "Кыргызча", "Пусто — покажем русское")}
      </fieldset>
      <fieldset className="grid gap-3 sm:grid-cols-3">
        <legend className="mb-2 text-xs font-medium text-foreground">Подпись под названием</legend>
        {text("description", "Русский")}
        {text("description_en", "English")}
        {text("description_kg", "Кыргызча")}
      </fieldset>
      <fieldset className="grid gap-3 sm:grid-cols-3">
        <legend className="mb-2 text-xs font-medium text-foreground">Норма и цены</legend>
        {number("weekly_credits", "Кредитов в неделю *")}
        {number("price_month", "Цена за месяц, сом", "Пусто — месяца нет")}
        {number(
          "price_year",
          "Цена за год, сом",
          yearSaving !== null && yearSaving > 0 ? `Год выгоднее 12 месяцев на ${yearSaving} %` : "Пусто — года нет",
        )}
        <Field label="Код *" error={fields.code} hint="Латиница, для отчётов и номера заказа">
          <input
            type="text"
            value={draft.code}
            maxLength={32}
            onChange={(e) => set("code", e.target.value)}
            disabled={busy}
            aria-invalid={Boolean(fields.code)}
            className={`${INPUT_LG} font-mono`}
          />
        </Field>
        {number("sort_order", "Порядок", "Меньше — левее на витрине")}
      </fieldset>
      <div className="flex flex-wrap gap-x-6 gap-y-2">
        <Switch on={draft.is_active} label="Продаётся" onChange={(v) => set("is_active", v)} disabled={busy} />
        <Switch
          on={draft.featured}
          label="Выделить на витрине"
          title="Рамка и «Популярный» — лучше держать выделенным один тариф"
          onChange={(v) => set("featured", v)}
          disabled={busy}
        />
      </div>

      <section aria-label="Расчёт" className="rounded-xl border border-border bg-surface-2/50 p-3">
        <div className="flex items-center gap-1.5 text-xs font-medium">
          <FiBarChart2 className="h-3.5 w-3.5 text-accent" aria-hidden />
          Если подписчик потратит всю норму
        </div>
        {!assumptions ? (
          <p className="mt-2 text-xs text-muted-2">Экономика не посчитана — нет пакета с ценой или курса.</p>
        ) : previews.every((p) => !p.preview) ? (
          <p className="mt-2 text-xs text-muted-2">Введите норму и хотя бы одну цену — покажем маржу.</p>
        ) : (
          <ul className="mt-2 space-y-1.5 text-xs">
            {previews.map(({ period, preview }) =>
              preview ? (
                <li key={period} className="flex flex-wrap items-center gap-x-3 gap-y-1 tabular-nums">
                  <span className="w-12 font-medium">{PERIOD_LABEL[period]}</span>
                  <span>{num(preview.credits)} кр</span>
                  <span>кредит {som(preview.pricePerCredit, 4)}</span>
                  <span>дешевле пакетов на {pct(preview.vsPackagesPct)}</span>
                  <span className={preview.profitAtFullUse < 0 ? "text-status-fail" : ""}>
                    прибыль {som(preview.profitAtFullUse)}
                  </span>
                  <MarginBadge value={preview.marginPct} />
                  <span className="text-muted-2">мин. наценка модели {pct(preview.safeMarkupPct, 0)}</span>
                </li>
              ) : null,
            )}
          </ul>
        )}
        {onSite && (
          <p className="mt-2 text-[11px] text-muted">
            На карточке сайта: <span className="font-medium text-foreground">{onSite}</span> в неделю
          </p>
        )}
        {perWeek.length > 0 && (
          <p className="mt-2 text-[11px] text-muted-2">
            В неделю: {perWeek.map((r) => `≈ ${num(r.perWeek)} × ${r.label}`).join(" · ")}
          </p>
        )}
        <p className="mt-2 text-[11px] text-muted-2">
          Предварительно, по текущим допущениям; точные цифры — в таблице после сохранения.
        </p>
      </section>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ */
/* Сводка и последние подписки                                         */
/* ------------------------------------------------------------------ */

export function StatsCard({ overview }: { overview: Overview }) {
  return (
    <section className={`${CARD} p-5`}>
      <CardHeader icon={<FiBarChart2 className={ICON} aria-hidden />} title="Сводка" />
      <div className="mt-4 grid grid-cols-1 gap-2 sm:grid-cols-3">
        <Fact label="Действующих подписок" value={num(overview.stats.live)} />
        <Fact label="Оплат за 30 дней" value={num(overview.stats.charges30d)} hint="Без возвращённых" />
        <Fact label="Выручка за 30 дней" value={som(overview.stats.revenue30d)} hint="Без возвращённых" />
      </div>
    </section>
  );
}

const dateOnly = (iso: string): string => {
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
};

export function RecentCard({ recent }: { recent: RecentSub[] }) {
  return (
    <section className={`${CARD} p-5`}>
      <CardHeader icon={<FiList className={ICON} aria-hidden />} title="Последние подписки" />
      {recent.length === 0 ? (
        <p className="mt-3 text-sm text-muted">Подписок ещё не было.</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[720px] text-xs">
            <thead>
              <tr className="border-b border-border">
                <th className={TH}>Пользователь</th>
                <th className={TH}>Тариф</th>
                <th className={TH}>Период</th>
                <th className={TH}>В неделю</th>
                <th className={TH}>Цена</th>
                <th className={TH}>Срок</th>
                <th className={TH}>Состояние</th>
              </tr>
            </thead>
            <tbody>
              {recent.map((s) => {
                const state = subState(s);
                return (
                  <tr key={s.id} className="border-b border-border/60 last:border-0">
                    <td className="max-w-[220px] truncate px-2 py-1.5" title={`id ${s.userId}`}>
                      {s.email || `id ${s.userId}`}
                    </td>
                    <td className={TD_TEXT}>{s.plan}</td>
                    <td className={TD_TEXT}>{PERIOD_LABEL[s.period]}</td>
                    <td className={TD}>{num(s.weeklyCredits)}</td>
                    <td className={TD}>{money(s.price, s.currency)}</td>
                    <td className={TD}>
                      {dateOnly(s.startsAt)} — {dateOnly(s.endsAt)}
                    </td>
                    <td className={TD_TEXT}>
                      <Badge tone={state.tone}>{state.label}</Badge>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
