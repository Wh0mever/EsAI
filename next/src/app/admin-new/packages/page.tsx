"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { fetchData } from "@/tools/fetchData";
import type { ApiResponse } from "@/tools/fetchData";
import { FiCheck } from "react-icons/fi";

/** Что выходит из настройки акции прямо сейчас (core/adminapi/serializers.py). */
type SaleNow = { active: boolean; price: string; seconds_left: number | null };

type Pkg = {
  id: number;
  name: string;
  tokens: number;
  bonus_tokens: number;
  price: number;
  badge: string;
  featured: boolean;
  is_active: boolean;
  sort_order: number;
  description: string;
  name_en: string;
  name_kg: string;
  badge_en: string;
  badge_kg: string;
  description_en: string;
  description_kg: string;
  /** Акция (ТЗ Fara 06.12.2026): процент и время окончания; 0 — без акции. */
  sale_percent: number;
  sale_ends_at: string | null;
  sale_now?: SaleNow;
};

type Editable = Pick<
  Pkg,
  | "tokens"
  | "price"
  | "badge"
  | "featured"
  | "is_active"
  | "name_en"
  | "name_kg"
  | "badge_en"
  | "badge_kg"
  | "description_en"
  | "description_kg"
  | "sale_percent"
  | "sale_ends_at"
>;

/** Больше сервер не примет (core/plans/sale.py, SALE_MAX_PERCENT). */
const SALE_MAX_PERCENT = 90;

/** Модель со своей наценкой ниже общей: у неё предел скидки свой, меньше. */
type BreakEvenException = {
  id: number;
  name: string;
  markup_pct: number;
  percent: number;
  by_package: Record<string, number>;
};

/**
 * До какой скидки генерации ещё окупаются (core/plans/sale.py, break_even):
 * percent — для акции на все пакеты сразу, by_package — для каждого пакета;
 * считается по общей наценке, а модели с наценкой ниже — в exceptions.
 */
type BreakEven = {
  percent: number;
  by_package: Record<string, number>;
  markup_pct: number;
  source: "video_floor" | "markup";
  exceptions?: BreakEvenException[];
  exceptions_more?: number;
};

function breakEvenBasis(limit: BreakEven): string {
  return limit.source === "markup"
    ? `общая наценка ${limit.markup_pct}%`
    : `видео продаётся не дешевле себестоимости +${limit.markup_pct}%`;
}

/** «Nano Banana (наценка 10%) — при скидке больше 9%; …» для подсказки. */
function exceptionsList(limit: BreakEven): string | null {
  const list = limit.exceptions ?? [];
  if (!list.length) return null;
  const rows = list.map((e) => `${e.name} (наценка ${e.markup_pct}%) — при скидке больше ${e.percent}%`);
  const more = limit.exceptions_more ? `; и ещё ${limit.exceptions_more}` : "";
  return `${rows.join("; ")}${more}`;
}

/** Предупреждение, если скидка больше безубыточной; null — всё в порядке. */
function overLimitText(percent: number, safe: number | undefined): string | null {
  if (safe === undefined || !(percent > safe)) return null;
  return `Скидка ${percent}% больше безубыточной (${safe}%): почти все генерации пойдут в минус.`;
}

/**
 * Модели-исключения, которые при этой скидке уйдут в минус (packageId — предел пакета,
 * без него — акции на все пакеты). null — таких нет или уже горит общее предупреждение.
 */
function exceptionsHitText(percent: number, limit: BreakEven | null, packageId?: number): string | null {
  if (!limit?.exceptions?.length || !(percent > 0)) return null;
  const main = packageId === undefined ? limit.percent : limit.by_package[String(packageId)];
  if (main !== undefined && percent > main) return null;
  const hit = limit.exceptions.filter((e) => {
    const safe = packageId === undefined ? e.percent : e.by_package[String(packageId)];
    return safe !== undefined && percent > safe;
  });
  if (!hit.length) return null;
  const names = hit.map((e) => `${e.name} (наценка ${e.markup_pct}%)`).join(", ");
  return `При скидке ${percent}% в минус уйдут генерации: ${names}. Остальные окупаются.`;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** Время для поля «дата и время» — по часам этого компьютера (Бишкек у клиента). */
function toLocalInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fromLocalInput(value: string): string | null {
  if (!value) return null;
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? null : d.toISOString();
}

function whenText(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ""
    : d.toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Отказ сервера по-человечески: {"detail": {"sale_ends_at": "…", "package": "Про"}} → «Про: …». */
function errorText(res: ApiResponse<unknown>): string {
  const detail = (res.data as { detail?: unknown } | null)?.detail;
  if (detail && typeof detail === "object") {
    const { package: pkg, ...rest } = detail as Record<string, unknown>;
    const text = Object.values(rest).flat().map(String).join(" ");
    return pkg ? `${String(pkg)}: ${text}` : text;
  }
  return typeof res.error === "string" && res.error ? res.error : "ошибка сервера";
}

/** Строка «что сейчас» под настройкой акции — по сохранённому состоянию. */
function saleStatus(p: Pkg): { tone: "live" | "over" | "none"; text: string } {
  if (p.sale_now?.active) {
    return {
      tone: "live",
      text: `Идёт: ${Number(p.sale_now.price).toLocaleString("ru-RU")} сом вместо ${Number(p.price).toLocaleString("ru-RU")} · до ${whenText(p.sale_ends_at)}`,
    };
  }
  if (p.sale_percent > 0 && p.sale_ends_at) return { tone: "over", text: `Закончилась ${whenText(p.sale_ends_at)}` };
  return { tone: "none", text: "Без акции" };
}

/**
 * Одна акция сразу на все пакеты (ТЗ: «регулируемая скидка для всех
 * пакетов»). Отдельно у пакета можно поставить свою — в его карточке ниже.
 */
function BulkSale({
  packages,
  limit,
  onApplied,
}: {
  packages: Pkg[];
  limit: BreakEven | null;
  onApplied: (list: Pkg[]) => void;
}) {
  const [percent, setPercent] = useState("");
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const live = packages.filter((p) => p.sale_now?.active);

  const apply = async (pct: number) => {
    setMsg(null);
    if (pct > 0) {
      if (!Number.isInteger(pct) || pct < 1 || pct > SALE_MAX_PERCENT) {
        setMsg({ ok: false, text: `Скидка — целое число от 1 до ${SALE_MAX_PERCENT}%.` });
        return;
      }
      const ends = fromLocalInput(until);
      if (!ends) {
        setMsg({ ok: false, text: "Укажите дату и время окончания акции." });
        return;
      }
      const over = overLimitText(pct, limit?.percent) ?? exceptionsHitText(pct, limit);
      if (
        !window.confirm(
          `Скидка ${pct}% на все пакеты до ${whenText(ends)}? Покупатели увидят её сразу.${over ? `\n\n${over}` : ""}`
        )
      ) {
        return;
      }
    } else if (!window.confirm("Снять акцию со всех пакетов? Цены сразу станут обычными.")) {
      return;
    }
    setBusy(true);
    const res = await fetchData<{ updated: number; packages: Pkg[] }>(
      "manage/packages/sale/",
      "POST",
      pct > 0 ? { percent: pct, ends_at: fromLocalInput(until) } : { percent: 0 },
      true
    );
    setBusy(false);
    if (res.ok && res.data) {
      onApplied(res.data.packages);
      setMsg({
        ok: true,
        text: pct > 0 ? `Готово: скидка ${pct}% на ${res.data.updated} пакет(а/ов).` : "Акция снята со всех пакетов.",
      });
    } else {
      setMsg({ ok: false, text: errorText(res) });
    }
  };

  return (
    <section className="rounded-2xl border border-border bg-surface p-5">
      <h2 className="text-base font-semibold">Акция на все пакеты</h2>
      <p className="mt-1 text-sm text-muted">
        Скидка для всех покупателей до указанного времени: на странице тарифов старая цена зачёркнута, на
        карточках идёт обратный отсчёт. Списывается цена со скидкой при любом способе оплаты. Скидка «при уходе
        со страницы» во время акции не показывается.
      </p>
      <p className="mt-1 text-xs text-muted-2">
        {live.length
          ? `Сейчас акция идёт у ${live.length} из ${packages.length} пакетов.`
          : "Сейчас акции нет."}
      </p>
      {limit && (
        <p className="mt-1 text-xs text-muted-2">
          Без убытка — скидка до {limit.percent}% на все пакеты ({breakEvenBasis(limit)}).
          {exceptionsList(limit) && <> Своя наценка ниже, в минус раньше: {exceptionsList(limit)}.</>} Комиссии
          банка и OpenRouter сюда не входят: настоящий запас на несколько процентов меньше.
        </p>
      )}
      <div className="mt-4 flex flex-wrap items-end gap-3">
        <label className="block">
          <span className="mb-1 block text-xs text-muted">Скидка, %</span>
          <input
            type="number"
            inputMode="numeric"
            min={1}
            max={SALE_MAX_PERCENT}
            className={`${INPUT} w-28`}
            value={percent}
            onChange={(e) => setPercent(e.target.value)}
          />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted">До (дата и время)</span>
          <input
            type="datetime-local"
            className={`${INPUT} w-56`}
            value={until}
            onChange={(e) => setUntil(e.target.value)}
          />
        </label>
        <button
          type="button"
          onClick={() => void apply(Number(percent))}
          disabled={busy}
          className="rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-on-accent transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {busy ? "Сохранение…" : "Применить ко всем пакетам"}
        </button>
        {packages.some((p) => p.sale_percent > 0) && (
          <button
            type="button"
            onClick={() => void apply(0)}
            disabled={busy}
            className="rounded-xl border border-border px-4 py-2 text-sm font-semibold text-foreground transition-colors hover:border-accent disabled:opacity-50"
          >
            Снять акцию со всех
          </button>
        )}
      </div>
      {(overLimitText(Number(percent), limit?.percent) ?? exceptionsHitText(Number(percent), limit)) && (
        <p className="mt-3 text-sm text-status-wait">
          {overLimitText(Number(percent), limit?.percent) ?? exceptionsHitText(Number(percent), limit)}
        </p>
      )}
      {msg && (
        <p role="status" className={`mt-3 text-sm ${msg.ok ? "text-emerald-400" : "text-status-fail"}`}>
          {msg.text}
        </p>
      )}
    </section>
  );
}

/** Что переводится в пакете: русский текст рядом, чтобы было с чего переводить. */
const TRANSLATABLE: { label: string; source: keyof Pkg; en: keyof Editable; kg: keyof Editable }[] = [
  { label: "Название", source: "name", en: "name_en", kg: "name_kg" },
  { label: "Бейдж", source: "badge", en: "badge_en", kg: "badge_kg" },
  { label: "Подпись", source: "description", en: "description_en", kg: "description_kg" },
];

const INPUT =
  "rounded-lg bg-surface-2 border border-border px-3 py-2 text-sm text-foreground focus:border-accent outline-none";

export default function AdminPackagesPage() {
  const [packages, setPackages] = useState<Pkg[]>([]);
  const [edits, setEdits] = useState<Record<number, Partial<Editable>>>({});
  const [saving, setSaving] = useState<Record<number, boolean>>({});
  const [savedFlash, setSavedFlash] = useState<Record<number, boolean>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  // Предел скидки без убытка зависит от цен пакетов: перечитываем после правок.
  const [limit, setLimit] = useState<BreakEven | null>(null);
  const [limitVersion, setLimitVersion] = useState(0);

  useEffect(() => {
    let alive = true;
    void fetchData<{ break_even: BreakEven | null }>("manage/packages/sale/", "GET", null, true).then((res) => {
      if (alive) setLimit(res.ok ? res.data?.break_even ?? null : null);
    });
    return () => {
      alive = false;
    };
  }, [limitVersion]);

  useEffect(() => {
    let alive = true;
    (async () => {
      const res = await fetchData<Pkg[]>("manage/packages/", "GET", null, true);
      if (!alive) return;
      if (res.ok && Array.isArray(res.data)) setPackages(res.data);
      else setError(res.error || "Не удалось загрузить пакеты");
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, []);

  const merged = useMemo(
    () => packages.map((p) => ({ ...p, ...(edits[p.id] || {}) })),
    [packages, edits]
  );

  const setField = <K extends keyof Editable>(id: number, key: K, value: Editable[K]) => {
    setEdits((prev) => {
      const base = packages.find((p) => p.id === id);
      const next = { ...(prev[id] || {}), [key]: value };
      if (base && base[key] === value) delete next[key];
      const out = { ...prev };
      if (Object.keys(next).length === 0) delete out[id];
      else out[id] = next;
      return out;
    });
  };

  const save = async (id: number) => {
    const patch = edits[id];
    if (!patch || Object.keys(patch).length === 0) return;
    if (patch.sale_percent && patch.sale_percent > 0) {
      const ends = "sale_ends_at" in patch ? patch.sale_ends_at : packages.find((p) => p.id === id)?.sale_ends_at;
      if (!ends) {
        alert("Укажите, до какого времени действует скидка.");
        return;
      }
    }
    setSaving((s) => ({ ...s, [id]: true }));
    const res = await fetchData<Pkg>(`manage/packages/${id}/`, "PATCH", patch, true);
    setSaving((s) => ({ ...s, [id]: false }));
    if (res.ok && res.data) {
      const updated = res.data;
      setPackages((prev) => prev.map((p) => (p.id === id ? { ...p, ...updated } : p)));
      setEdits((prev) => {
        const out = { ...prev };
        delete out[id];
        return out;
      });
      setSavedFlash((f) => ({ ...f, [id]: true }));
      setTimeout(() => setSavedFlash((f) => ({ ...f, [id]: false })), 2000);
      setLimitVersion((v) => v + 1);
    } else {
      alert(`Не удалось сохранить: ${errorText(res)}`);
    }
  };

  // Акцию «всем» поставили или сняли — у карточек свежие значения с сервера,
  // недосохранённые правки акции в них больше не к месту.
  const onBulkApplied = (list: Pkg[]) => {
    setPackages(list);
    setLimitVersion((v) => v + 1);
    setEdits((prev) => {
      const out: Record<number, Partial<Editable>> = {};
      for (const [key, patch] of Object.entries(prev)) {
        const rest = { ...patch };
        delete rest.sale_percent;
        delete rest.sale_ends_at;
        if (Object.keys(rest).length) out[Number(key)] = rest;
      }
      return out;
    });
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-40 animate-pulse rounded-lg bg-surface-2" />
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-64 animate-pulse rounded-2xl bg-surface-2" />
          ))}
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-2xl border border-border bg-surface p-6 text-sm text-muted">
        Ошибка загрузки: {error}
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Пакеты кредитов</h1>
        <p className="mt-1 text-sm text-muted">
          Цены и наполнение пакетов, которые видят пользователи на странице пополнения.
        </p>
        {/* Правка пакета сдвигает сразу все цены «по наценке» — пусть это видно здесь. */}
        <p className="mt-1 text-xs text-muted-2">
          Самый дешёвый кредит среди пакетов — основа всех цен в режиме «наценка».{" "}
          <Link href="/admin-new/settings#pricing" className="text-accent underline-offset-2 hover:underline">
            Цены и наценка
          </Link>
        </p>
      </div>

      <BulkSale packages={packages} limit={limit} onApplied={onBulkApplied} />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {merged.map((p) => {
          const dirty = Boolean(edits[p.id]);
          const saved = packages.find((x) => x.id === p.id) ?? p;
          const status = saleStatus(saved);
          const over =
            overLimitText(p.sale_percent, limit?.by_package[String(p.id)]) ??
            exceptionsHitText(p.sale_percent, limit, p.id);
          return (
            <div
              key={p.id}
              className={`rounded-2xl border border-border bg-surface p-5 ${
                p.is_active ? "" : "opacity-60"
              }`}
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <div className="text-base font-semibold">{p.name}</div>
                  {p.bonus_tokens > 0 && (
                    <div className="mt-0.5 text-xs text-muted-2">
                      + бонус: {p.bonus_tokens.toLocaleString("ru-RU")} кр
                    </div>
                  )}
                </div>
                {p.featured && (
                  <span className="rounded-full bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent">
                    Featured
                  </span>
                )}
              </div>

              <div className="mt-4 space-y-3">
                <label className="block">
                  <span className="mb-1 block text-xs text-muted">Кредиты</span>
                  <input
                    type="number"
                    min={0}
                    className={`${INPUT} w-full`}
                    value={p.tokens}
                    onChange={(e) => setField(p.id, "tokens", Number(e.target.value))}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-muted">Цена, сом</span>
                  <input
                    type="number"
                    min={0}
                    className={`${INPUT} w-full`}
                    value={p.price}
                    onChange={(e) => setField(p.id, "price", Number(e.target.value))}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-xs text-muted">
                    Бейдж (например «Хит»)
                  </span>
                  <input
                    type="text"
                    className={`${INPUT} w-full`}
                    value={p.badge}
                    onChange={(e) => setField(p.id, "badge", e.target.value)}
                  />
                </label>
                {/* Своя акция у пакета: процент и время окончания. */}
                <div className="rounded-xl border border-border bg-surface-2/50 p-3">
                  <div className="text-xs font-medium text-muted">Акция</div>
                  <div className="mt-2 grid grid-cols-[6rem_1fr] gap-2">
                    <label className="block">
                      <span className="mb-1 block text-xs text-muted-2">Скидка, %</span>
                      <input
                        type="number"
                        inputMode="numeric"
                        min={0}
                        max={SALE_MAX_PERCENT}
                        className={`${INPUT} w-full`}
                        value={p.sale_percent}
                        onChange={(e) => setField(p.id, "sale_percent", Math.max(0, Math.trunc(Number(e.target.value) || 0)))}
                      />
                    </label>
                    <label className="block min-w-0">
                      <span className="mb-1 block text-xs text-muted-2">До (дата и время)</span>
                      <input
                        type="datetime-local"
                        className={`${INPUT} w-full min-w-0`}
                        value={toLocalInput(p.sale_ends_at)}
                        onChange={(e) => setField(p.id, "sale_ends_at", fromLocalInput(e.target.value))}
                      />
                    </label>
                  </div>
                  <p
                    className={`mt-2 text-xs ${
                      status.tone === "live" ? "font-medium text-accent" : "text-muted-2"
                    }`}
                  >
                    {status.text}
                  </p>
                  {over && <p className="mt-1 text-xs text-status-wait">{over}</p>}
                </div>
                <div className="flex items-center gap-5 pt-1">
                  <label className="inline-flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-accent"
                      checked={p.featured}
                      onChange={(e) => setField(p.id, "featured", e.target.checked)}
                    />
                    Выделенный
                  </label>
                  <label className="inline-flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      className="h-4 w-4 accent-accent"
                      checked={p.is_active}
                      onChange={(e) => setField(p.id, "is_active", e.target.checked)}
                    />
                    Активен
                  </label>
                </div>
              </div>

              {/* Переводы витрины. Свёрнуты: заходят сюда обычно за ценой и
                  наполнением, а переводы правят редко. */}
              <details className="mt-4 rounded-xl border border-border bg-surface-2/50 p-3">
                <summary className="cursor-pointer text-sm font-medium text-muted hover:text-foreground">
                  Переводы витрины (EN / KG)
                </summary>
                <p className="mt-2 text-xs text-muted-2">
                  Пусто — на английской и кыргызской странице покажется русский текст.
                </p>
                <div className="mt-3 space-y-3">
                  {TRANSLATABLE.map((f) => (
                    <div key={f.en} className="space-y-1.5">
                      <div className="text-xs text-muted">
                        {f.label}
                        <span className="ml-1.5 text-muted-2">
                          — {String(p[f.source] || "").trim() || "пусто"}
                        </span>
                      </div>
                      <input
                        type="text"
                        placeholder="EN"
                        className={`${INPUT} w-full`}
                        value={String(p[f.en] ?? "")}
                        onChange={(e) => setField(p.id, f.en, e.target.value)}
                      />
                      <input
                        type="text"
                        placeholder="KG"
                        className={`${INPUT} w-full`}
                        value={String(p[f.kg] ?? "")}
                        onChange={(e) => setField(p.id, f.kg, e.target.value)}
                      />
                    </div>
                  ))}
                </div>
              </details>

              <div className="mt-5 flex h-9 items-center">
                {savedFlash[p.id] ? (
                  <span className="inline-flex items-center gap-1 text-sm font-medium text-emerald-400">
                    <FiCheck className="h-4 w-4" /> Сохранено
                  </span>
                ) : dirty ? (
                  <button
                    onClick={() => save(p.id)}
                    disabled={Boolean(saving[p.id])}
                    className="rounded-xl bg-accent px-4 py-2 text-sm font-semibold text-on-accent transition-opacity hover:opacity-90 disabled:opacity-50"
                  >
                    {saving[p.id] ? "Сохранение…" : "Сохранить"}
                  </button>
                ) : (
                  <span className="text-xs text-muted-2">Без изменений</span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}
