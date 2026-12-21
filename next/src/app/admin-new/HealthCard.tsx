"use client";

import { useCallback, useEffect, useState } from "react";
import { FiAlertOctagon, FiAlertTriangle, FiCheckCircle, FiChevronDown, FiRefreshCw } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";

/**
 * «Работа сайта» — GET manage/health/ (adminapi/health.py). Проверка идёт на сервере раз в пять
 * минут и сама шлёт пуш, если что-то сломалось; здесь — та же сводка глазами.
 */

type Level = "ok" | "warn" | "crit";
type Check = { key: string; title: string; level: Level; text: string };
type Health = { level: Level; checks: Check[]; checked_at: string };

const LOOK: Record<Level, { icon: typeof FiCheckCircle; text: string; box: string; word: string }> = {
  ok: { icon: FiCheckCircle, text: "text-emerald-400", box: "border-border", word: "Всё работает" },
  warn: { icon: FiAlertTriangle, text: "text-orange-400", box: "border-orange-500/40", word: "Нужно внимание" },
  crit: { icon: FiAlertOctagon, text: "text-red-400", box: "border-red-500/50", word: "Есть поломка" },
};
const ORDER: Record<Level, number> = { crit: 0, warn: 1, ok: 2 };
const REFRESH_MS = 60_000;

export default function HealthCard() {
  const [data, setData] = useState<Health | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);

  const load = useCallback(async (fresh = false) => {
    if (fresh) setBusy(true);
    const res = await fetchData<Health>(`manage/health/${fresh ? "?fresh=1" : ""}`, "GET", null, true);
    if (fresh) setBusy(false);
    setFailed(!res.ok);
    if (res.ok && res.data) setData(res.data);
  }, []);

  useEffect(() => {
    const tick = () => document.visibilityState === "visible" && void load();
    tick();
    const timer = window.setInterval(tick, REFRESH_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, [load]);

  const level: Level = failed ? "warn" : data?.level ?? "ok";
  const look = LOOK[level];
  const Icon = look.icon;
  const rows = [...(data?.checks ?? [])].sort((a, b) => ORDER[a.level] - ORDER[b.level]);
  const bad = rows.filter((r) => r.level !== "ok");
  const shown = open ? rows : bad;

  return (
    <section aria-label="Работа сайта" className={`rounded-2xl border bg-surface p-5 ${look.box}`}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Icon className={`h-6 w-6 shrink-0 ${data || failed ? look.text : "text-muted-2"}`} aria-hidden />
          <div className="min-w-0">
            <div role="status" className="font-semibold">
              {failed ? "Сводка не загрузилась" : data ? look.word : "Проверяем…"}
            </div>
            <div className="text-xs text-muted-2">
              {data
                ? `Проверено в ${new Date(data.checked_at).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}`
                : "Диск, генерации, почта, оплаты, копия базы"}
            </div>
          </div>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => void load(true)}
            disabled={busy}
            className="inline-flex min-h-9 items-center gap-2 rounded-full border border-border bg-surface-2 px-4 text-sm font-medium hover:bg-surface-3 disabled:opacity-50"
          >
            <FiRefreshCw className={busy ? "animate-spin motion-reduce:animate-none" : ""} aria-hidden /> Проверить
          </button>
          {rows.length > 0 && (
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              aria-expanded={open}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-full px-3 text-sm text-muted hover:text-foreground"
            >
              {open ? "Свернуть" : "Подробно"}
              <FiChevronDown className={`transition-transform motion-reduce:transition-none ${open ? "rotate-180" : ""}`} aria-hidden />
            </button>
          )}
        </div>
      </div>
      {shown.length > 0 && (
        <ul className="mt-4 grid gap-2 sm:grid-cols-2">
          {shown.map((r) => {
            const RowIcon = LOOK[r.level].icon;
            return (
              <li key={r.key} className="flex items-start gap-2.5 rounded-xl border border-border bg-surface-2 px-3 py-2.5">
                <RowIcon className={`mt-0.5 h-4 w-4 shrink-0 ${LOOK[r.level].text}`} aria-hidden />
                <div className="min-w-0">
                  <div className="text-sm font-medium">{r.title}</div>
                  <div className="break-words text-xs text-muted">{r.text}</div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
