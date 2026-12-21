"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  FiBell,
  FiCheck,
  FiMail,
  FiPause,
  FiPlay,
  FiPlus,
  FiRefreshCw,
  FiSend,
  FiSmartphone,
  FiTrash2,
} from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import AutoNudgeCard from "./AutoNudgeCard";
import MailLimitCard from "./MailLimitCard";

/**
 * «Рассылки»: письмо на почту, уведомление на сайте (в профиле — «Уведомления») и пуш
 * в браузер/на телефон — одним окном. Сервер: /api/manage/mailing/ (mails/broadcast.py).
 * Запускает рассылку только главный администратор; письма уходят порциями (лимиты почты
 * хостинга), уведомления на сайте — всем сразу. Сверху — автонапоминание новичкам (AutoNudgeCard):
 * его запуски живут в своей карточке, в общий список не попадают.
 */

type Channel = "email" | "site" | "push";
type AudienceKind = "all" | "paid" | "unpaid" | "new" | "old" | "idle" | "list";
type Audience = { kind: AudienceKind; days?: number; list?: string };
type Stat = { total: number; sent: number; failed: number; pending: number; skipped: number };
type Progress = { email: Stat; push: Stat; site: { total: number }; eta_minutes: number | null };
type Status = "draft" | "sending" | "paused" | "done" | "cancelled";
type Broadcast = {
  id: number;
  name: string;
  channels: Channel[];
  subject: string;
  body: string;
  button_text: string;
  button_url: string;
  audience: Audience;
  status: Status;
  created_by: string;
  started_by: string;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
  last_tick_at: string | null;
  last_error: string;
  progress: Progress | null;
};
type Limits = {
  per_minute: number;
  per_day: number;
  sent_24h: number;
  /** Сколько писем в час принимает почта хостинга на весь сайт. */
  hourly_limit: number;
  /** Сколько из них держим для кодов входа. */
  hourly_reserve: number;
  /** Сколько остаётся рассылкам. 0 — рассылкам места нет. */
  bulk_per_hour: number;
  sent_60m: number;
  codes_refused_24h: number;
  refused_24h: number;
  last_refusal_at: string | null;
  accepted_before_refusal: number | null;
};
type Counts = { users: number; email: number; site: number; push: number; unsubscribed: number };
type ListPayload = { items: Broadcast[]; limits: Limits; can_start: boolean };
type Form = Pick<Broadcast, "name" | "channels" | "subject" | "body" | "button_text" | "button_url" | "audience">;

const INPUT =
  "w-full rounded-lg bg-surface-2 border border-border px-3 py-2 text-sm text-foreground placeholder:text-muted-2 focus:border-accent outline-none";
const BTN =
  "inline-flex items-center justify-center gap-2 rounded-full border border-border bg-surface-2 px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-50";
const BTN_GOLD =
  "inline-flex items-center justify-center gap-2 rounded-full bg-accent px-5 py-2 text-sm font-semibold text-[#141414] transition hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-50";

const CHANNELS: { key: Channel; label: string; hint: string; icon: typeof FiMail }[] = [
  { key: "email", label: "Письмо на почту", hint: "без почты-заглушки Telegram и отписавшихся", icon: FiMail },
  { key: "site", label: "Уведомление на сайте", hint: "в профиле → «Уведомления», появится сразу", icon: FiBell },
  { key: "push", label: "Пуш", hint: "тем, кто разрешил уведомления в браузере или на телефоне", icon: FiSmartphone },
];

const AUDIENCES: { key: AudienceKind; label: string }[] = [
  { key: "all", label: "Всем пользователям" },
  { key: "paid", label: "Тем, кто хоть раз платил" },
  { key: "unpaid", label: "Тем, кто ещё не платил" },
  { key: "new", label: "Зарегистрированным за последние N дней" },
  { key: "old", label: "Зарегистрированным раньше, чем N дней назад" },
  { key: "idle", label: "Зарегистрировались за N дней и ещё ничего не создали" },
  { key: "list", label: "Отдельным людям (почты или ID)" },
];

const STATUS: Record<Status, { label: string; cls: string }> = {
  draft: { label: "Черновик", cls: "bg-surface-3 text-muted" },
  sending: { label: "Идёт отправка", cls: "bg-accent/15 text-accent" },
  paused: { label: "Пауза", cls: "bg-orange-500/15 text-orange-400" },
  done: { label: "Завершена", cls: "bg-emerald-500/15 text-emerald-400" },
  cancelled: { label: "Остановлена", cls: "bg-red-500/15 text-red-400" },
};

const nf = new Intl.NumberFormat("ru-RU");
const num = (n: number | undefined) => nf.format(n || 0);

function fmtDate(iso: string | null) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function fmtDuration(minutes: number | null) {
  if (minutes === null) return "при таком лимите почты письма не уйдут";
  if (minutes <= 1) return "около минуты";
  if (minutes >= 48 * 60) return `около ${num(Math.ceil(minutes / 1440))} дн.`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `около ${h} ч ${m} мин` : `около ${m} мин`;
}

function toForm(b: Broadcast): Form {
  return {
    name: b.name,
    channels: b.channels,
    subject: b.subject,
    body: b.body,
    button_text: b.button_text,
    button_url: b.button_url,
    audience: { kind: b.audience?.kind || "all", days: b.audience?.days, list: b.audience?.list },
  };
}

/** Сколько займут письма: в минуту, в час и в сутки — по самому тесному пределу (как broadcast.eta_minutes). */
function mailMinutes(count: number, l: Limits): number | null {
  if (count <= 0) return 0;
  if (l.bulk_per_hour <= 0) return null;
  return Math.max(
    Math.ceil(count / Math.max(1, l.per_minute)),
    Math.floor((count - 1) / l.bulk_per_hour) * 60,
    Math.floor((count - 1) / Math.max(1, l.per_day)) * 1440,
  );
}

/** При тесном лимите письма рассылки идут, только когда в этот час почти не просили кодов входа. */
const bulkNote = (l: Limits) =>
  l.bulk_per_hour > 0 && l.bulk_per_hour < 20 ? " или дольше: коды входа идут первыми" : "";

/** Выбор получателей с числом дней «N». */
function withDays(kind: AudienceKind) {
  return kind === "new" || kind === "old" || kind === "idle";
}

function audienceText(a: Audience) {
  const base = AUDIENCES.find((x) => x.key === a.kind)?.label || "—";
  return a.days ? base.replace("N", String(a.days)) : base;
}

export default function AdminMailingPage() {
  const [items, setItems] = useState<Broadcast[]>([]);
  const [limits, setLimits] = useState<Limits>({
    per_minute: 20, per_day: 3000, sent_24h: 0, hourly_limit: 5, hourly_reserve: 4, bulk_per_hour: 1, sent_60m: 0,
    codes_refused_24h: 0, refused_24h: 0, last_refusal_at: null, accepted_before_refusal: null,
  });
  const [canStart, setCanStart] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [counts, setCounts] = useState<Counts | null>(null);
  const [previewHtml, setPreviewHtml] = useState("");
  const [testEmail, setTestEmail] = useState("");
  const [confirmOpen, setConfirmOpen] = useState(false);
  // «Сейчас» для подсказки «отправка давно не двигалась»; обновляется вместе с прогрессом.
  const [now, setNow] = useState(() => Date.now());

  const selected = useMemo(() => items.find((b) => b.id === selectedId) || null, [items, selectedId]);
  const isDraft = selected?.status === "draft";

  // Выбор рассылки: форма — из неё (не эффектом, чтобы не перерисовывать дважды).
  const select = useCallback((b: Broadcast | null) => {
    setSelectedId(b ? b.id : null);
    setForm(b ? toForm(b) : null);
    setDirty(false);
    setNotice(null);
  }, []);

  const applyList = useCallback((res: Awaited<ReturnType<typeof fetchData<ListPayload>>>, first: boolean) => {
    if (!res.ok || !res.data) {
      setLoadError(res.error || "Не удалось загрузить рассылки");
      setLoading(false);
      return;
    }
    setItems(res.data.items);
    setLimits((prev) => ({ ...prev, ...res.data!.limits }));
    setCanStart(res.data.can_start);
    setLoading(false);
    if (first) select(res.data.items[0] || null);
  }, [select]);

  const load = useCallback(async () => {
    applyList(await fetchData<ListPayload>("manage/mailing/", "GET", null, true), false);
  }, [applyList]);

  useEffect(() => {
    let alive = true;
    (async () => {
      const res = await fetchData<ListPayload>("manage/mailing/", "GET", null, true);
      if (alive) applyList(res, true);
    })();
    return () => {
      alive = false;
    };
  }, [applyList]);

  // Идёт отправка — обновляем прогресс каждые 5 с.
  const running = selected?.status === "sending" || selected?.status === "paused";
  useEffect(() => {
    if (!running || selectedId === null) return;
    const id = window.setInterval(async () => {
      const res = await fetchData<Broadcast>(`manage/mailing/${selectedId}/`, "GET", null, true);
      if (res.ok && res.data) setItems((prev) => prev.map((b) => (b.id === res.data!.id ? res.data! : b)));
      setNow(Date.now());
    }, 5000);
    return () => window.clearInterval(id);
  }, [running, selectedId]);

  // Сколько получателей — при смене условий (с задержкой, чтобы не дёргать сервер на каждую букву).
  const audienceKey = form ? JSON.stringify(form.audience) : "";
  useEffect(() => {
    if (!form) return;
    let alive = true;
    const t = window.setTimeout(async () => {
      const res = await fetchData<Counts>("manage/mailing/audience/", "POST", { audience: form.audience }, true);
      if (!alive) return;
      setCounts(res.ok && res.data ? res.data : null);
    }, 450);
    return () => {
      alive = false;
      window.clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [audienceKey]);

  // Превью письма — по теме, тексту и кнопке.
  const previewKey = form ? `${form.subject}\u0000${form.body}\u0000${form.button_text}\u0000${form.button_url}` : "";
  useEffect(() => {
    if (!form) return;
    let alive = true;
    const t = window.setTimeout(async () => {
      const res = await fetchData<{ html: string }>(
        "manage/mailing/preview/",
        "POST",
        { subject: form.subject, body: form.body, button_text: form.button_text, button_url: form.button_url },
        true,
      );
      if (alive && res.ok && res.data) setPreviewHtml(res.data.html);
    }, 600);
    return () => {
      alive = false;
      window.clearTimeout(t);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [previewKey]);

  const patch = (p: Partial<Form>) => {
    setForm((f) => (f ? { ...f, ...p } : f));
    setDirty(true);
  };

  const replaceItem = (b: Broadcast) => setItems((prev) => prev.map((x) => (x.id === b.id ? b : x)));

  const save = async (): Promise<boolean> => {
    if (!selected || !form || !isDraft) return true;
    if (!dirty) return true;
    setBusy("save");
    const res = await fetchData<Broadcast>(`manage/mailing/${selected.id}/`, "PATCH", form, true);
    setBusy(null);
    if (!res.ok || !res.data) {
      setNotice({ tone: "error", text: res.error || "Не удалось сохранить" });
      return false;
    }
    replaceItem(res.data);
    setDirty(false);
    return true;
  };

  const create = async () => {
    setBusy("create");
    const res = await fetchData<Broadcast>("manage/mailing/", "POST", { name: "" }, true);
    setBusy(null);
    if (!res.ok || !res.data) {
      setNotice({ tone: "error", text: res.error || "Не удалось создать рассылку" });
      return;
    }
    setItems((prev) => [res.data!, ...prev]);
    select(res.data);
  };

  const removeDraft = async () => {
    if (!selected || !isDraft) return;
    if (!window.confirm("Удалить этот черновик?")) return;
    setBusy("delete");
    const res = await fetchData(`manage/mailing/${selected.id}/`, "DELETE", null, true);
    setBusy(null);
    if (!res.ok && res.status !== 204) {
      setNotice({ tone: "error", text: res.error || "Не удалось удалить" });
      return;
    }
    const rest = items.filter((b) => b.id !== selected.id);
    setItems(rest);
    select(rest[0] || null);
  };

  const sendTest = async () => {
    if (!selected) return;
    if (!(await save())) return;
    setBusy("test");
    const res = await fetchData<{ ok: boolean }>(
      `manage/mailing/${selected.id}/test/`,
      "POST",
      { email: testEmail.trim() },
      true,
    );
    setBusy(null);
    setNotice(
      res.ok
        ? {
            tone: "ok",
            text: "Пробная отправка ушла: проверьте почту (и папку «Спам»), уведомления в профиле и пуш.",
          }
        : { tone: "error", text: res.error || "Пробная отправка не ушла" },
    );
  };

  const openConfirm = async () => {
    if (!(await save())) return;
    setConfirmOpen(true);
  };

  const start = async () => {
    if (!selected) return;
    setBusy("start");
    const res = await fetchData<Broadcast>(`manage/mailing/${selected.id}/start/`, "POST", {}, true);
    setBusy(null);
    setConfirmOpen(false);
    if (!res.ok || !res.data) {
      setNotice({ tone: "error", text: res.error || "Не удалось запустить" });
      return;
    }
    replaceItem(res.data);
    setNotice({ tone: "ok", text: "Рассылка запущена." });
    void load();
  };

  const action = async (kind: "cancel" | "resume") => {
    if (!selected) return;
    if (kind === "cancel" && !window.confirm("Остановить отправку? Тем, кому ещё не ушло, письма и пуши не придут.")) return;
    setBusy(kind);
    const res = await fetchData<Broadcast>(`manage/mailing/${selected.id}/${kind}/`, "POST", {}, true);
    setBusy(null);
    if (!res.ok || !res.data) {
      setNotice({ tone: "error", text: res.error || "Не получилось" });
      return;
    }
    replaceItem(res.data);
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-40 animate-pulse rounded-lg bg-surface-2" />
        <div className="h-96 animate-pulse rounded-2xl bg-surface-2" />
      </div>
    );
  }
  if (loadError) {
    return <div className="rounded-2xl border border-border bg-surface p-6 text-sm text-red-400">Ошибка загрузки: {loadError}</div>;
  }

  const emailCount = form?.channels.includes("email") ? counts?.email || 0 : 0;
  const emailMinutes = mailMinutes(emailCount, limits);
  const stalled =
    selected?.status === "sending" &&
    selected.last_tick_at &&
    // Между часовыми порциями сервер сам ждёт до часа: это не остановка.
    now - new Date(selected.last_tick_at).getTime() > 75 * 60 * 1000;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-semibold">Рассылки</h1>
          <p className="mt-1 max-w-3xl text-sm text-muted">
            Письмо на почту, уведомление на сайте и пуш — одним окном. Сначала отправьте пробу себе, потом
            запускайте.
          </p>
        </div>
        <button type="button" onClick={create} disabled={busy === "create"} className={BTN_GOLD}>
          <FiPlus /> Новая рассылка
        </button>
      </div>

      <MailLimitCard limits={limits} canEdit={canStart} onSaved={setLimits} />

      {notice && (
        <div
          role={notice.tone === "error" ? "alert" : "status"}
          className={`rounded-xl border px-4 py-3 text-sm ${
            notice.tone === "error" ? "border-red-500/40 bg-red-500/10 text-red-300" : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
          }`}
        >
          {notice.text}
        </div>
      )}

      <AutoNudgeCard />

      <div className="grid grid-cols-[minmax(0,1fr)] gap-6 lg:grid-cols-[300px_minmax(0,1fr)]">
        {/* Список */}
        <aside className="min-w-0 space-y-2">
          {items.length === 0 && (
            <div className="rounded-2xl border border-dashed border-border p-5 text-sm text-muted">
              Рассылок пока нет. Нажмите «Новая рассылка».
            </div>
          )}
          {items.map((b) => {
            const st = STATUS[b.status];
            const p = b.progress;
            const done = p ? p.email.sent + p.email.failed + p.email.skipped : 0;
            const pct = p && p.email.total ? Math.round((done / p.email.total) * 100) : null;
            return (
              <button
                key={b.id}
                type="button"
                onClick={async () => {
                  if (dirty && !(await save())) return;
                  select(b);
                }}
                className={`w-full rounded-2xl border p-3 text-left transition-colors ${
                  b.id === selectedId ? "border-accent/60 bg-accent/[0.06]" : "border-border bg-surface hover:bg-surface-2"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="min-w-0 truncate text-sm font-medium">{b.name || b.subject || `Рассылка №${b.id}`}</span>
                  <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] ${st.cls}`}>{st.label}</span>
                </div>
                <div className="mt-1 flex items-center gap-2 text-xs text-muted-2">
                  {b.channels.includes("email") && <FiMail aria-label="почта" />}
                  {b.channels.includes("site") && <FiBell aria-label="сайт" />}
                  {b.channels.includes("push") && <FiSmartphone aria-label="пуш" />}
                  <span className="truncate">{fmtDate(b.started_at || b.created_at)}</span>
                </div>
                {pct !== null && (
                  <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-3">
                    <div className="h-full bg-accent" style={{ width: `${pct}%` }} />
                  </div>
                )}
              </button>
            );
          })}
        </aside>

        {/* Редактор / ход отправки */}
        {selected && form ? (
          <section className="min-w-0 space-y-5 rounded-2xl border border-border bg-surface p-4 sm:p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className={`rounded-full px-2.5 py-1 text-xs ${STATUS[selected.status].cls}`}>{STATUS[selected.status].label}</span>
              <span className="text-xs text-muted-2">
                Создал {selected.created_by || "—"} · {fmtDate(selected.created_at)}
                {selected.started_at && ` · запустил ${selected.started_by || "—"} ${fmtDate(selected.started_at)}`}
              </span>
            </div>

            {!isDraft && selected.progress && (
              <RunPanel
                b={selected}
                stalled={Boolean(stalled)}
                canStart={canStart}
                busy={busy}
                onCancel={() => action("cancel")}
                onResume={() => action("resume")}
              />
            )}

            <fieldset disabled={!isDraft} className="min-w-0 space-y-5 disabled:opacity-80">
              <label className="block space-y-1">
                <span className="text-xs text-muted">Название (видно только в админке)</span>
                <input className={INPUT} value={form.name} maxLength={200} onChange={(e) => patch({ name: e.target.value })} placeholder="Например: Новая модель видео, ноябрь" />
              </label>

              <div className="space-y-2">
                <span className="text-xs text-muted">Куда отправить</span>
                <div className="grid grid-cols-[minmax(0,1fr)] gap-2 sm:grid-cols-3">
                  {CHANNELS.map((c) => {
                    const on = form.channels.includes(c.key);
                    const n = counts ? counts[c.key] : null;
                    return (
                      <label
                        key={c.key}
                        className={`flex min-w-0 cursor-pointer items-start gap-2.5 rounded-xl border p-3 text-sm has-[input:focus-visible]:ring-2 has-[input:focus-visible]:ring-accent/70 ${
                          on ? "border-accent/50 bg-accent/[0.06]" : "border-border"
                        }`}
                      >
                        <input
                          type="checkbox"
                          className="mt-0.5 h-4 w-4 shrink-0 accent-accent"
                          checked={on}
                          onChange={(e) =>
                            patch({
                              channels: e.target.checked ? [...form.channels, c.key] : form.channels.filter((x) => x !== c.key),
                            })
                          }
                        />
                        <span className="min-w-0">
                          <span className="flex items-center gap-1.5 font-medium">
                            <c.icon className="shrink-0" aria-hidden="true" /> {c.label}
                          </span>
                          {/* У отправленной — сколько ушло, видно в прогрессе сверху; здесь живой подсчёт только для черновика. */}
                          {isDraft && <span className="mt-0.5 block text-lg font-semibold tabular-nums">{n === null ? "…" : num(n)}</span>}
                          <span className="block text-[11px] leading-snug text-muted-2">{c.hint}</span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[minmax(0,1fr)_160px]">
                <label className="block space-y-1">
                  <span className="text-xs text-muted">Кому</span>
                  <select
                    className={INPUT}
                    value={form.audience.kind}
                    onChange={(e) => {
                      const kind = e.target.value as AudienceKind;
                      patch({ audience: { kind, days: withDays(kind) ? form.audience.days || (kind === "idle" ? 7 : 30) : undefined, list: kind === "list" ? form.audience.list || "" : undefined } });
                    }}
                  >
                    {AUDIENCES.map((a) => (
                      <option key={a.key} value={a.key}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                </label>
                {withDays(form.audience.kind) && (
                  <label className="block space-y-1">
                    <span className="text-xs text-muted">N дней</span>
                    <input
                      type="number"
                      min={1}
                      max={3650}
                      className={INPUT}
                      value={form.audience.days ?? 30}
                      onChange={(e) => patch({ audience: { ...form.audience, days: Math.max(1, Number(e.target.value) || 1) } })}
                    />
                  </label>
                )}
              </div>
              {form.audience.kind === "list" && (
                <label className="block space-y-1">
                  <span className="text-xs text-muted">Почты или ID пользователей — через запятую, пробел или с новой строки</span>
                  <textarea
                    rows={4}
                    className={`${INPUT} font-mono`}
                    value={form.audience.list || ""}
                    onChange={(e) => patch({ audience: { ...form.audience, list: e.target.value } })}
                    placeholder={"name@gmail.com\n1234"}
                  />
                </label>
              )}

              <label className="block space-y-1">
                <span className="text-xs text-muted">Тема письма / заголовок уведомления</span>
                <input className={INPUT} value={form.subject} maxLength={150} onChange={(e) => patch({ subject: e.target.value })} placeholder="Например: В EsAI появилась новая модель видео" />
              </label>

              <label className="block space-y-1">
                <span className="text-xs text-muted">Текст</span>
                <textarea
                  rows={9}
                  className={INPUT}
                  value={form.body}
                  maxLength={10000}
                  onChange={(e) => patch({ body: e.target.value })}
                  placeholder={"Здравствуйте!\n\nПустая строка — новый абзац. Ссылки (https://…) станут кликабельными."}
                />
                <span className="block text-[11px] text-muted-2">
                  Пуш покажет начало текста (до 180 знаков), уведомление на сайте — текст целиком.
                </span>
              </label>

              <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[200px_minmax(0,1fr)]">
                <label className="block space-y-1">
                  <span className="text-xs text-muted">Кнопка (необязательно)</span>
                  <input className={INPUT} value={form.button_text} maxLength={60} onChange={(e) => patch({ button_text: e.target.value })} placeholder="Попробовать" />
                </label>
                <label className="block space-y-1">
                  <span className="text-xs text-muted">Ссылка кнопки</span>
                  <input className={INPUT} value={form.button_url} maxLength={500} onChange={(e) => patch({ button_url: e.target.value })} placeholder="https://esai.kg/creative или /creative" />
                </label>
              </div>
            </fieldset>

            <div className="space-y-2">
              <span className="text-xs text-muted">Как увидит письмо получатель</span>
              <iframe
                title="Превью письма"
                // Скрипты в превью запрещены; same-origin — чтобы окно рисовалось в том же процессе
                // (HTML собирает сервер из экранированного текста).
                sandbox="allow-same-origin"
                srcDoc={previewHtml}
                className="h-[520px] w-full rounded-xl border border-border bg-white"
              />
            </div>

            {isDraft && (
              <div className="space-y-3 border-t border-border pt-4">
                <div className="flex flex-wrap items-center gap-2">
                  <button type="button" onClick={() => void save()} disabled={!dirty || busy === "save"} className={BTN}>
                    <FiCheck /> {dirty ? "Сохранить" : "Сохранено"}
                  </button>
                  <button type="button" onClick={removeDraft} disabled={busy === "delete"} className={BTN}>
                    <FiTrash2 /> Удалить черновик
                  </button>
                </div>
                <div className="flex flex-wrap items-end gap-2">
                  <label className="min-w-0 flex-1 space-y-1 sm:max-w-xs">
                    <span className="text-xs text-muted">Проба — на этот адрес (пусто — на вашу почту)</span>
                    <input className={INPUT} type="email" value={testEmail} onChange={(e) => setTestEmail(e.target.value)} placeholder="you@gmail.com" />
                  </label>
                  <button type="button" onClick={sendTest} disabled={busy === "test"} className={BTN}>
                    <FiSend /> {busy === "test" ? "Отправляю…" : "Отправить пробу себе"}
                  </button>
                  <button
                    type="button"
                    onClick={openConfirm}
                    disabled={!canStart || busy === "start"}
                    title={canStart ? undefined : "Запускает только главный администратор"}
                    className={BTN_GOLD}
                  >
                    <FiPlay /> Запустить рассылку
                  </button>
                </div>
                {!canStart && <p className="text-xs text-muted-2">Запустить рассылку может только главный администратор.</p>}
              </div>
            )}
          </section>
        ) : (
          <div className="rounded-2xl border border-dashed border-border p-8 text-center text-sm text-muted">
            Выберите рассылку слева или создайте новую.
          </div>
        )}
      </div>

      {confirmOpen && form && selected && (
        <div className="fixed inset-0 z-[1100] flex items-center justify-center bg-black/70 p-4" role="dialog" aria-modal="true" aria-labelledby="mail-confirm-title">
          <div className="w-full max-w-md space-y-4 rounded-2xl border border-border bg-surface p-5">
            <h2 id="mail-confirm-title" className="text-lg font-semibold">Запустить рассылку?</h2>
            <p className="text-sm text-muted">
              «{form.subject || "без темы"}» — {audienceText(form.audience).toLowerCase()}.
            </p>
            <ul className="space-y-2 text-sm">
              {form.channels.includes("email") && (
                <li className="flex gap-2">
                  <FiMail className="mt-0.5 shrink-0 text-accent" />
                  <span>
                    Письма: <b>{num(counts?.email)}</b> — {fmtDuration(emailMinutes)}{bulkNote(limits)}
                  </span>
                </li>
              )}
              {form.channels.includes("site") && (
                <li className="flex gap-2">
                  <FiBell className="mt-0.5 shrink-0 text-accent" />
                  <span>
                    Уведомления на сайте: <b>{num(counts?.site)}</b> — сразу, отменить нельзя
                  </span>
                </li>
              )}
              {form.channels.includes("push") && (
                <li className="flex gap-2">
                  <FiSmartphone className="mt-0.5 shrink-0 text-accent" />
                  <span>
                    Пуш: <b>{num(counts?.push)}</b>
                  </span>
                </li>
              )}
            </ul>
            <p className="text-xs text-muted-2">Письма и пуши можно остановить во время отправки.</p>
            <div className="flex flex-wrap justify-end gap-2">
              <button type="button" onClick={() => setConfirmOpen(false)} className={BTN}>
                Отмена
              </button>
              <button type="button" onClick={start} disabled={busy === "start"} className={BTN_GOLD}>
                <FiPlay /> {busy === "start" ? "Запускаю…" : "Запустить"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function Bar({ label, s }: { label: string; s: Stat }) {
  const done = s.sent + s.failed + s.skipped;
  const pct = s.total ? Math.round((done / s.total) * 100) : 0;
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-baseline justify-between gap-2 text-sm">
        <span className="font-medium">{label}</span>
        <span className="tabular-nums text-muted">
          ушло {num(s.sent)} из {num(s.total)}
          {s.failed > 0 && ` · не ушло ${num(s.failed)}`}
          {s.skipped > 0 && ` · пропущено ${num(s.skipped)}`}
        </span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-surface-3">
        <div className="h-full bg-accent transition-[width]" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function RunPanel({
  b,
  stalled,
  canStart,
  busy,
  onCancel,
  onResume,
}: {
  b: Broadcast;
  stalled: boolean;
  canStart: boolean;
  busy: string | null;
  onCancel: () => void;
  onResume: () => void;
}) {
  const p = b.progress!;
  const running = b.status === "sending" || b.status === "paused";
  return (
    <div className="space-y-3 rounded-xl border border-border bg-surface-2/60 p-4">
      {b.channels.includes("email") && <Bar label="Письма" s={p.email} />}
      {b.channels.includes("push") && <Bar label="Пуш" s={p.push} />}
      {b.channels.includes("site") && (
        <div className="flex items-baseline justify-between text-sm">
          <span className="font-medium">Уведомления на сайте</span>
          <span className="tabular-nums text-muted">{num(p.site.total)} — доставлены сразу</span>
        </div>
      )}
      {b.status === "sending" && p.email.pending > 0 && (
        <p className="text-xs text-muted-2">Осталось писем: {num(p.email.pending)} — {fmtDuration(p.eta_minutes)}.</p>
      )}
      {b.last_error && running && <p className="text-xs text-orange-400">{b.last_error}</p>}
      {stalled && <p className="text-xs text-orange-400">Отправка давно не двигалась — нажмите «Продолжить».</p>}
      {running && (
        <div className="flex flex-wrap gap-2">
          {(b.status === "paused" || stalled) && (
            <button type="button" onClick={onResume} disabled={!canStart || busy === "resume"} className={BTN}>
              <FiRefreshCw /> Продолжить
            </button>
          )}
          <button type="button" onClick={onCancel} disabled={busy === "cancel"} className={BTN}>
            <FiPause /> Остановить
          </button>
        </div>
      )}
    </div>
  );
}
