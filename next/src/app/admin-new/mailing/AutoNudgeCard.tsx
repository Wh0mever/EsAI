"use client";

import { useEffect, useState } from "react";
import { FiBell, FiChevronDown, FiMail, FiSend, FiSmartphone, FiZap } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";

/**
 * «Автонапоминание новичкам» (просьба Fara 05.12.2026): человеку, который зарегистрировался и за N часов
 * ничего не создал, один раз уходит письмо, уведомление на сайте и пуш. Сервер: /api/manage/mailing/auto/
 * (mails/auto.py) — задача раз в час, ночью не шлёт. Смотреть могут все сотрудники, менять — главный
 * администратор; каждое изменение пишется в журнал действий.
 */

type Channel = "email" | "site" | "push";
type Stat = { total: number; sent: number; failed: number; pending: number; skipped: number };
type Run = {
  id: number;
  name: string;
  status: "draft" | "sending" | "paused" | "done" | "cancelled";
  started_at: string | null;
  progress: { email: Stat; push: Stat; site: { total: number } } | null;
};
type Stats = {
  sent_total: number;
  sent_7d: number;
  created_after: number;
  paid_after: number;
  waiting: number;
  in_send_hours: boolean;
};
type Auto = {
  is_enabled: boolean;
  delay_hours: number;
  delay_choices: number[];
  channels: Channel[];
  subject: string;
  body: string;
  button_text: string;
  button_url: string;
  send_hours: [number, number];
  catch_up_hours: number;
  last_run_at: string | null;
  updated_at: string | null;
  updated_by: string;
  stats: Stats;
  runs: Run[];
  can_edit: boolean;
};
type Form = Pick<Auto, "delay_hours" | "channels" | "subject" | "body" | "button_text" | "button_url">;

const INPUT =
  "w-full rounded-lg bg-surface-2 border border-border px-3 py-2 text-sm text-foreground placeholder:text-muted-2 focus:border-accent outline-none";
const BTN =
  "inline-flex items-center justify-center gap-2 rounded-full border border-border bg-surface-2 px-4 py-2 text-sm font-medium text-foreground transition-colors hover:bg-surface-3 disabled:cursor-not-allowed disabled:opacity-50";
const BTN_GOLD =
  "inline-flex items-center justify-center gap-2 rounded-full bg-accent px-5 py-2 text-sm font-semibold text-[#141414] transition hover:brightness-105 disabled:cursor-not-allowed disabled:opacity-50";

const CHANNELS: { key: Channel; label: string; icon: typeof FiMail }[] = [
  { key: "email", label: "Письмо", icon: FiMail },
  { key: "site", label: "На сайте", icon: FiBell },
  { key: "push", label: "Пуш", icon: FiSmartphone },
];

const nf = new Intl.NumberFormat("ru-RU");
const num = (n: number | undefined) => nf.format(n || 0);
const pct = (part: number, whole: number) => (whole ? Math.round((part * 100) / whole) : 0);

function fmtDate(iso: string | null) {
  if (!iso) return "—";
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? "—"
    : d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function hoursText(h: number) {
  if (h % 24 === 0) {
    const d = h / 24;
    return d === 1 ? "сутки" : `${d} суток`;
  }
  return `${h} ч`;
}

function toForm(a: Auto): Form {
  return {
    delay_hours: a.delay_hours,
    channels: a.channels,
    subject: a.subject,
    body: a.body,
    button_text: a.button_text,
    button_url: a.button_url,
  };
}

export default function AutoNudgeCard() {
  const [data, setData] = useState<Auto | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [dirty, setDirty] = useState(false);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const [testEmail, setTestEmail] = useState("");
  const [loadError, setLoadError] = useState<string | null>(null);

  const apply = (a: Auto) => {
    setData(a);
    setForm(toForm(a));
    setDirty(false);
  };

  useEffect(() => {
    let alive = true;
    (async () => {
      const res = await fetchData<Auto>("manage/mailing/auto/", "GET", null, true);
      if (!alive) return;
      if (res.ok && res.data) {
        setData(res.data);
        setForm(toForm(res.data));
      } else setLoadError(res.error || "Не удалось загрузить автонапоминание");
    })();
    return () => {
      alive = false;
    };
  }, []);

  if (loadError) {
    return <div className="rounded-2xl border border-border bg-surface p-4 text-sm text-red-400">Автонапоминание: {loadError}</div>;
  }
  if (!data || !form) {
    return <div className="h-28 animate-pulse rounded-2xl bg-surface-2" />;
  }

  const s = data.stats;
  const canEdit = data.can_edit;
  const patch = (p: Partial<Form>) => {
    setForm((f) => (f ? { ...f, ...p } : f));
    setDirty(true);
  };

  const send = async (body: Partial<Form> & { is_enabled?: boolean }, okText: string) => {
    setBusy("save");
    setNotice(null);
    const res = await fetchData<Auto>("manage/mailing/auto/", "PATCH", body, true);
    setBusy(null);
    if (!res.ok || !res.data) {
      setNotice({ tone: "error", text: res.error || "Не удалось сохранить" });
      return false;
    }
    apply(res.data);
    setNotice({ tone: "ok", text: okText });
    return true;
  };

  const toggle = async () => {
    const next = !data.is_enabled;
    if (next) {
      const who = s.waiting
        ? `При ближайшем запуске его получат ${num(s.waiting)} чел. — все, кто зарегистрировался за последние ${hoursText(
            form.delay_hours + data.catch_up_hours,
          )} (но раньше чем ${hoursText(form.delay_hours)} назад) и ничего не создал.`
        : "Сейчас под условия никто не попадает — напоминания пойдут по мере регистраций.";
      if (!window.confirm(`Включить автонапоминание?\n\n${who}`)) return;
    }
    await send(dirty ? { ...form, is_enabled: next } : { is_enabled: next }, next ? "Автонапоминание включено." : "Автонапоминание выключено.");
  };

  const sendTest = async () => {
    if (dirty && !(await send(form, "Сохранено."))) return;
    setBusy("test");
    const res = await fetchData<{ ok: boolean }>("manage/mailing/auto/test/", "POST", { email: testEmail.trim() }, true);
    setBusy(null);
    setNotice(
      res.ok
        ? { tone: "ok", text: "Пробная отправка ушла: проверьте почту (и «Спам»), уведомления в профиле и пуш." }
        : { tone: "error", text: res.error || "Пробная отправка не ушла" },
    );
  };

  // Запуск ушёл на паузу (почта не отвечала) — продолжить можно прямо отсюда.
  const resume = async (id: number) => {
    setBusy("resume");
    setNotice(null);
    const res = await fetchData(`manage/mailing/${id}/resume/`, "POST", {}, true);
    const fresh = await fetchData<Auto>("manage/mailing/auto/", "GET", null, true);
    setBusy(null);
    if (fresh.ok && fresh.data) setData(fresh.data);
    setNotice(res.ok ? { tone: "ok", text: "Отправка продолжена." } : { tone: "error", text: res.error || "Не получилось продолжить" });
  };

  let waitingHint = "новые появятся по мере регистраций";
  if (s.waiting && !data.is_enabled) waitingHint = "получили бы, если включить";
  else if (s.waiting) waitingHint = s.in_send_hours ? "получат в ближайший час" : `получат утром, после ${data.send_hours[0]}:00`;
  const tiles = [
    { label: "Ждут сейчас", value: num(s.waiting), hint: waitingHint },
    { label: "Получили", value: num(s.sent_total), hint: `за 7 дней — ${num(s.sent_7d)}` },
    { label: "Потом что-то создали", value: num(s.created_after), hint: s.sent_total ? `${pct(s.created_after, s.sent_total)} % получивших` : "—" },
    { label: "Потом оплатили", value: num(s.paid_after), hint: s.sent_total ? `${pct(s.paid_after, s.sent_total)} % получивших` : "—" },
  ];

  return (
    <section aria-labelledby="auto-nudge-title" className="space-y-4 rounded-2xl border border-border bg-surface p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 max-w-3xl">
          <h2 id="auto-nudge-title" className="flex flex-wrap items-center gap-2 text-base font-semibold">
            <FiZap className="shrink-0 text-accent" aria-hidden="true" /> Автонапоминание новичкам
            <span
              className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                data.is_enabled ? "bg-emerald-500/15 text-emerald-400" : "bg-surface-3 text-muted"
              }`}
            >
              {data.is_enabled ? "Включено" : "Выключено"}
            </span>
          </h2>
          <p className="mt-1 text-sm text-muted">
            Кто зарегистрировался и за {hoursText(data.delay_hours)} ничего не создал, один раз получит это сообщение. Ночью
            (с {data.send_hours[1]}:00 до {data.send_hours[0]}:00 по Бишкеку) не отправляем — уйдёт утром.
            {data.last_run_at && <> Последний запуск — {fmtDate(data.last_run_at)}.</>}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={BTN} onClick={() => setOpen((v) => !v)} aria-expanded={open} aria-controls="auto-nudge-settings">
            Текст и настройки <FiChevronDown className={`transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true" />
          </button>
          {canEdit && (
            <button type="button" className={data.is_enabled ? BTN : BTN_GOLD} onClick={toggle} disabled={busy !== null}>
              {data.is_enabled ? "Выключить" : "Включить"}
            </button>
          )}
        </div>
      </div>

      <dl className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {tiles.map((t) => (
          <div key={t.label} className="min-w-0 rounded-xl border border-border bg-surface-2/50 p-3">
            <dt className="text-xs text-muted">{t.label}</dt>
            <dd className="mt-0.5 text-xl font-semibold tabular-nums">{t.value}</dd>
            <dd className="text-[11px] leading-snug text-muted-2">{t.hint}</dd>
          </div>
        ))}
      </dl>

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

      {open && (
        <div id="auto-nudge-settings" className="space-y-4 border-t border-border pt-4">
          {!canEdit && <p className="text-xs text-status-wait">Менять текст и включать может только главный администратор.</p>}
          <fieldset disabled={!canEdit || busy !== null} className="min-w-0 space-y-4 disabled:opacity-80">
            <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[minmax(0,1fr)_200px]">
              <div className="space-y-1">
                <span className="text-xs text-muted">Куда отправить</span>
                <div className="flex flex-wrap gap-2">
                  {CHANNELS.map((c) => {
                    const on = form.channels.includes(c.key);
                    return (
                      <label
                        key={c.key}
                        className={`inline-flex cursor-pointer items-center gap-2 rounded-full border px-3 py-1.5 text-sm has-[input:focus-visible]:ring-2 has-[input:focus-visible]:ring-accent/70 ${
                          on ? "border-accent/50 bg-accent/[0.06]" : "border-border"
                        }`}
                      >
                        <input
                          type="checkbox"
                          className="h-4 w-4 accent-accent"
                          checked={on}
                          onChange={(e) =>
                            patch({ channels: e.target.checked ? [...form.channels, c.key] : form.channels.filter((x) => x !== c.key) })
                          }
                        />
                        <c.icon aria-hidden="true" /> {c.label}
                      </label>
                    );
                  })}
                </div>
              </div>
              <label className="block space-y-1">
                <span className="text-xs text-muted">Через сколько после регистрации</span>
                <select className={INPUT} value={form.delay_hours} onChange={(e) => patch({ delay_hours: Number(e.target.value) })}>
                  {data.delay_choices.map((h) => (
                    <option key={h} value={h}>
                      {hoursText(h)}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <label className="block space-y-1">
              <span className="text-xs text-muted">Тема письма / заголовок уведомления</span>
              <input className={INPUT} value={form.subject} maxLength={150} onChange={(e) => patch({ subject: e.target.value })} />
            </label>
            <label className="block space-y-1">
              <span className="text-xs text-muted">Текст</span>
              <textarea rows={6} className={INPUT} value={form.body} maxLength={10000} onChange={(e) => patch({ body: e.target.value })} />
              <span className="block text-[11px] text-muted-2">
                Пустая строка — новый абзац. Пуш покажет начало текста (до 180 знаков). Цены и числа лучше не писать: они меняются,
                а текст остаётся.
              </span>
            </label>
            <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-[200px_minmax(0,1fr)]">
              <label className="block space-y-1">
                <span className="text-xs text-muted">Кнопка</span>
                <input className={INPUT} value={form.button_text} maxLength={60} onChange={(e) => patch({ button_text: e.target.value })} />
              </label>
              <label className="block space-y-1">
                <span className="text-xs text-muted">Ссылка кнопки</span>
                <input className={INPUT} value={form.button_url} maxLength={500} onChange={(e) => patch({ button_url: e.target.value })} />
              </label>
            </div>
            {canEdit && (
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" className={BTN_GOLD} onClick={() => send(form, "Сохранено.")} disabled={!dirty}>
                  Сохранить
                </button>
                {dirty && <span className="text-xs text-status-wait">Есть несохранённые изменения</span>}
              </div>
            )}
          </fieldset>

          <div className="flex flex-wrap items-end gap-2 border-t border-border pt-4">
            <label className="block min-w-[220px] flex-1 space-y-1 sm:max-w-sm">
              <span className="text-xs text-muted">Пробная отправка себе (письмо, сайт и пуш — только вам)</span>
              <input
                type="email"
                className={INPUT}
                value={testEmail}
                onChange={(e) => setTestEmail(e.target.value)}
                placeholder="ваша почта"
              />
            </label>
            <button type="button" className={BTN} onClick={sendTest} disabled={busy !== null || (dirty && !canEdit)}>
              <FiSend aria-hidden="true" /> Отправить пробу
            </button>
          </div>

          {data.runs.length > 0 && (
            <div className="space-y-2 border-t border-border pt-4">
              <h3 className="text-xs font-medium text-muted">Последние запуски</h3>
              <ul className="space-y-1.5 text-sm">
                {data.runs.map((r) => (
                  <li key={r.id} className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-lg bg-surface-2/50 px-3 py-2">
                    <span className="font-medium tabular-nums">{fmtDate(r.started_at)}</span>
                    <span className="text-muted">на сайте: {num(r.progress?.site.total)}</span>
                    <span className="text-muted">
                      писем: {num(r.progress?.email.sent)} из {num(r.progress?.email.total)}
                    </span>
                    <span className="text-muted">
                      пушей: {num(r.progress?.push.sent)} из {num(r.progress?.push.total)}
                    </span>
                    {r.status === "sending" && <span className="text-accent">отправляется</span>}
                    {r.status === "paused" && (
                      <span className="inline-flex items-center gap-2 text-orange-400">
                        пауза: почта не отвечала
                        {canEdit && (
                          <button type="button" className="underline underline-offset-2 hover:text-orange-300" onClick={() => resume(r.id)} disabled={busy !== null}>
                            продолжить
                          </button>
                        )}
                      </span>
                    )}
                    {r.status === "cancelled" && <span className="text-red-400">остановлен</span>}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {data.updated_by && (
            <p className="text-[11px] text-muted-2">
              Последнее изменение: {data.updated_by}, {fmtDate(data.updated_at)}.
            </p>
          )}
        </div>
      )}
    </section>
  );
}
