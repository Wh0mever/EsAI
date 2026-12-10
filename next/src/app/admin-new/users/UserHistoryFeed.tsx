"use client";

/**
 * «История действий» человека для сотрудника (Fara, 10.12.2026): та же лента,
 * что он видит в профиле, плюс служебное — сырой ответ провайдера, модель,
 * id журнала и транзакции, meta. GET /api/manage/users/<id>/history/.
 * Ежедневные бонусы здесь не склеиваются: сотруднику нужна каждая строка.
 */
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { fetchData } from "@/tools/fetchData";
import { areaLabel, rowDomId, rowTitle, signed, type HistoryItem } from "@/components/profile/ActionHistory";

type AdminExtra = {
  admin?: {
    tx_id?: number;
    reason?: string;
    meta?: Record<string, unknown>;
    genlog_id?: number | null;
    legacy?: boolean;
    raw_delta?: number;
    raw_balance_after?: number;
    status?: string;
    model?: string;
    provider?: string;
    provider_id?: string;
    error?: string;
    scene_id?: number | null;
    params?: Record<string, unknown>;
    cost_usd?: string | null;
  };
};
type Item = HistoryItem & AdminExtra;
type Summary = { days: number; spent: number; received: number; failed: number };
type Page = {
  items: Item[];
  next: string | null;
  summary?: Summary;
  user?: { id: number; email: string; username: string; token_balance: number };
};
type Filter = "all" | "spend" | "income" | "failed";
type Loaded = { key: string; items: Item[]; next: string | null; error: string | null };
type More = { key: string; loading: boolean; error: string | null };

const EMPTY: Item[] = [];
const NO_MORE: More = { key: "", loading: false, error: null };

const FILTERS: [Filter, string][] = [
  ["all", "Все"],
  ["spend", "Списания"],
  ["income", "Пополнения"],
  ["failed", "Не получилось"],
];

function feedUrl(userId: number, filter: Filter, cursor: string | null): string {
  const params = new URLSearchParams({ filter, limit: "50", lang: "ru" });
  if (cursor) params.set("cursor", cursor);
  return `manage/users/${userId}/history/?${params.toString()}`;
}

const loadError = (status?: number) => `Не удалось загрузить ленту (${status || "сеть"})`;

const fmt = (s: string) =>
  new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit", hour: "2-digit", minute: "2-digit" });

export default function UserHistoryFeed({ userId }: { userId: number }) {
  // Админка — на русском, как и запрос (lang=ru): подписи не зависят от языка сайта у сотрудника.
  const { t, ready } = useTranslation("history", { useSuspense: false, lng: "ru" });
  useTranslation("creative", { useSuspense: false, lng: "ru" });
  const [filter, setFilter] = useState<Filter>("all");
  // Поколение растёт при выборе фильтра и «Повторить»: старые страницы не всплывают и не дописываются.
  const [generation, setGeneration] = useState(0);
  const key = `${userId}|${filter}|${generation}`;
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  // Итог за 30 дней — свой у человека и от фильтра не зависит: при переключении не исчезает.
  const [summary, setSummary] = useState<{ userId: number; value: Summary } | null>(null);
  const [more, setMore] = useState<More>(NO_MORE);
  const focusTarget = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchData<Page>(feedUrl(userId, filter, null), "GET", null, true).then((res) => {
      if (cancelled) return;
      const ok = res.ok && !!res.data && Array.isArray(res.data.items);
      if (ok && res.data!.summary) setSummary({ userId, value: res.data!.summary });
      setLoaded({
        key,
        items: ok ? res.data!.items : [],
        next: ok ? res.data!.next || null : null,
        error: ok ? null : loadError(res.status),
      });
    });
    return () => {
      cancelled = true;
    };
  }, [userId, filter, key]);

  const current = loaded && loaded.key === key ? loaded : null;
  const items = current?.items ?? EMPTY;
  const next = current?.next ?? null;
  const loading = !current;
  const error = current?.error ?? null;
  const shownSummary = summary && summary.userId === userId ? summary.value : null;
  const moreLoading = more.key === key && more.loading;
  const moreError = more.key === key ? more.error : null;

  useEffect(() => {
    const target = focusTarget.current;
    if (!target || !current) return;
    focusTarget.current = null;
    document.getElementById(target)?.focus();
  }, [current]);

  const chooseFilter = (f: Filter) => {
    if (f === filter) return;
    setFilter(f);
    setGeneration((g) => g + 1);
  };

  const loadMore = async () => {
    if (!next || moreLoading) return;
    const k = key;
    const cursor = next;
    setMore({ key: k, loading: true, error: null });
    const res = await fetchData<Page>(feedUrl(userId, filter, cursor), "GET", null, true);
    const ok = res.ok && !!res.data && Array.isArray(res.data.items);
    setMore((m) => (m.key === k ? { key: k, loading: false, error: ok ? null : loadError(res.status) } : m));
    if (!ok) return;
    const page = res.data!;
    if (page.items[0]) focusTarget.current = rowDomId(page.items[0].id);
    setLoaded((prev) =>
      prev && prev.key === k && prev.next === cursor
        ? { ...prev, items: [...prev.items, ...page.items], next: page.next || null }
        : prev,
    );
  };

  if (!ready) return <div className="h-24 animate-pulse rounded-xl bg-surface-2" />;

  return (
    <div className="flex flex-col gap-3">
      {shownSummary && (
        <p className="text-sm text-muted">
          За {shownSummary.days} дней: списано <b className="text-foreground">{shownSummary.spent.toLocaleString("ru-RU")} кр</b>,
          начислено <b className="text-foreground">{shownSummary.received.toLocaleString("ru-RU")} кр</b>, не получилось{" "}
          <b className="text-foreground">{shownSummary.failed}</b> (за них ничего не списано).
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {FILTERS.map(([f, label]) => (
          <button
            key={f}
            type="button"
            aria-pressed={filter === f}
            onClick={() => chooseFilter(f)}
            className={`rounded-lg border px-3 py-1.5 text-xs transition-colors ${
              filter === f ? "border-accent text-accent" : "border-border text-muted hover:text-foreground"
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {error && (
        <p className="text-sm text-status-fail">
          {error}{" "}
          <button type="button" onClick={() => setGeneration((g) => g + 1)} className="underline text-foreground">
            Повторить
          </button>
        </p>
      )}
      {loading && <div className="h-24 animate-pulse rounded-xl bg-surface-2" />}
      {!loading && !error && items.length === 0 && <p className="text-sm text-muted">Пока ничего нет.</p>}

      {items.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-border">
          <table className="w-full min-w-[720px] text-sm">
            <thead>
              <tr className="border-b border-border text-left text-xs uppercase tracking-wide text-muted-2">
                <th className="px-3 py-2 font-medium">Когда</th>
                <th className="px-3 py-2 font-medium">Что</th>
                <th className="px-3 py-2 font-medium">Кредиты</th>
                <th className="px-3 py-2 font-medium">Итог</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <FeedRow key={item.id} item={item} t={t} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      {moreError && <p className="text-sm text-status-fail">{moreError}</p>}
      {next && (
        <button
          type="button"
          onClick={loadMore}
          aria-disabled={moreLoading}
          className="self-start rounded-lg border border-border px-3 py-1.5 text-xs text-muted hover:text-foreground aria-disabled:opacity-50 aria-disabled:cursor-wait"
        >
          {moreLoading ? "Загружаю…" : moreError ? "Повторить" : "Показать ещё"}
        </button>
      )}
    </div>
  );
}

function FeedRow({ item, t }: { item: Item; t: (k: string, o?: Record<string, unknown>) => string }) {
  const a = item.admin || {};
  const failed = item.status === "failed";
  const running = item.status === "running";
  const area = areaLabel(item.area, t);
  // Название модели как на сайте; если в журнале другое (id у провайдера) — рядом в скобках.
  const model = item.model && a.model && a.model !== item.model ? `${item.model} (${a.model})` : item.model || a.model || "";
  const ids = [
    a.tx_id ? `tx ${a.tx_id}` : "",
    a.genlog_id ? `журнал ${a.genlog_id}` : "",
    a.scene_id ? `сцена ${a.scene_id}` : "",
    a.reason ? a.reason : "",
  ].filter(Boolean);
  const raw = a.meta && Object.keys(a.meta).length ? a.meta : a.params && Object.keys(a.params).length ? a.params : null;

  return (
    <tr id={rowDomId(item.id)} tabIndex={-1} className="border-b border-border align-top outline-none last:border-0 focus-visible:bg-surface-2">
      <td className="whitespace-nowrap px-3 py-2 text-muted">{fmt(item.at)}</td>
      <td className="px-3 py-2">
        <div className="font-medium text-foreground">{rowTitle(item, t)}</div>
        <div className="text-xs text-muted">{[area, model, ids.join(" · ")].filter(Boolean).join(" · ")}</div>
        {item.text && <div className="text-xs text-muted line-clamp-2">{t("history:quoted", { text: item.text })}</div>}
        {item.note && <div className="text-xs text-muted">{t(`history:note.${item.note}`, { defaultValue: item.note })}</div>}
        {failed && a.error && (
          <details className="mt-1 text-xs">
            <summary className="cursor-pointer text-muted">Ответ провайдера</summary>
            <pre className="mt-1 max-w-[560px] whitespace-pre-wrap break-all rounded-lg bg-surface-2 p-2 text-[11px] text-muted">
              {a.error}
            </pre>
          </details>
        )}
        {raw && (
          <details className="mt-1 text-xs">
            <summary className="cursor-pointer text-muted-2">Служебные данные</summary>
            <pre className="mt-1 max-w-[560px] whitespace-pre-wrap break-all rounded-lg bg-surface-2 p-2 text-[11px] text-muted">
              {JSON.stringify(raw, null, 2)}
            </pre>
          </details>
        )}
      </td>
      <td className="whitespace-nowrap px-3 py-2">
        <div className={`font-bold ${item.credits > 0 ? "text-status-ok" : item.credits < 0 ? "text-foreground" : "text-muted"}`}>
          {signed(item.credits, "ru-RU")} кр
        </div>
        {item.balance_after !== undefined && <div className="text-xs text-muted-2">баланс {item.balance_after.toLocaleString("ru-RU")}</div>}
        {a.legacy && (
          <div className="text-xs text-status-wait" title="До пересчёта кредитов ÷1000 (30.06.2026)">
            старый масштаб: {(a.raw_delta ?? 0).toLocaleString("ru-RU")}
          </div>
        )}
        {failed && !!item.planned && <div className="text-xs text-muted-2">стоило бы {item.planned} кр</div>}
        {running && !!item.planned && <div className="text-xs text-muted-2">спишется {item.planned} кр при готовности</div>}
        {a.cost_usd && <div className="text-xs text-muted-2">себестоимость ${a.cost_usd}</div>}
      </td>
      <td className="px-3 py-2 text-xs">
        {failed ? (
          <span className="text-status-fail">
            Не получилось — {t(`history:error.${item.error || "other"}`, { defaultValue: item.error || "" })}
            <br />
            <span className="text-muted">кредиты не списаны</span>
          </span>
        ) : running ? (
          <span className="text-status-progress">В работе</span>
        ) : item.credits === 0 ? (
          <span className="text-muted">Бесплатно</span>
        ) : item.credits < 0 ? (
          <span className="text-foreground">Списано</span>
        ) : (
          <span className="text-status-ok">Начислено</span>
        )}
      </td>
    </tr>
  );
}
