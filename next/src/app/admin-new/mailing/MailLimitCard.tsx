"use client";

import { useState } from "react";
import { FiAlertTriangle, FiMail } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";

/**
 * Почта хостинга: сколько писем в час она принимает и сколько из них достаётся рассылкам.
 *
 * С 09.12.2026 хостинг принимает от сайта пять писем в час на всё: одна рассылка забирала их
 * целиком, и люди не получали код входа. Поэтому часть мест всегда держим для кодов, а
 * рассылка идёт на остаток. Подняли лимит на хостинге — главный администратор меняет число здесь.
 */

export type MailLimits = {
  per_minute: number;
  per_day: number;
  sent_24h: number;
  hourly_limit: number;
  hourly_reserve: number;
  bulk_per_hour: number;
  sent_60m: number;
  codes_refused_24h: number;
  refused_24h: number;
  last_refusal_at: string | null;
  accepted_before_refusal: number | null;
};

const nf = (n: number | null | undefined) => (n ?? 0).toLocaleString("ru-RU");

const when = (iso: string) =>
  new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

export default function MailLimitCard<T extends MailLimits>({
  limits,
  canEdit,
  onSaved,
}: {
  limits: T;
  canEdit: boolean;
  onSaved: (next: T) => void;
}) {
  const [value, setValue] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    setSaving(true);
    setError("");
    const res = await fetchData<T>("manage/mailing/limits/", "PATCH", { hourly_limit: Number(value) }, true);
    setSaving(false);
    if (!res.ok || !res.data) {
      setError((res.data as { detail?: string } | null)?.detail || "Не сохранилось. Попробуйте ещё раз.");
      return;
    }
    onSaved(res.data);
    setValue(null);
  };

  const tiles: [string, string][] = [
    ["Почта принимает в час", nf(limits.hourly_limit)],
    ["Ушло за последний час", nf(limits.sent_60m)],
    ["Держим для кодов входа", nf(limits.hourly_reserve)],
    ["Остаётся рассылкам в час", nf(limits.bulk_per_hour)],
  ];

  return (
    <section aria-labelledby="mail-limit-title" className="space-y-4 rounded-2xl border border-border bg-surface p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="mail-limit-title" className="flex items-center gap-2 text-base font-semibold">
          <FiMail className="text-accent" aria-hidden /> Почта хостинга
        </h2>
        {canEdit &&
          (value === null ? (
            <button
              type="button"
              onClick={() => setValue(String(limits.hourly_limit))}
              className="min-h-9 rounded-full border border-border bg-surface-2 px-4 text-sm font-medium hover:bg-surface-3"
            >
              Изменить лимит
            </button>
          ) : (
            <form
              className="flex flex-wrap items-center gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                void save();
              }}
            >
              <label className="flex items-center gap-2 text-sm text-muted">
                Писем в час
                <input
                  type="number"
                  min={1}
                  required
                  autoFocus
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  className="w-24 rounded-lg border border-border bg-surface-2 px-3 py-1.5 text-foreground outline-none focus:border-accent"
                />
              </label>
              <button
                type="submit"
                disabled={saving}
                className="min-h-9 rounded-full bg-accent px-4 text-sm font-semibold text-[#141414] disabled:opacity-50"
              >
                Сохранить
              </button>
              <button type="button" onClick={() => setValue(null)} className="min-h-9 px-2 text-sm text-muted hover:text-foreground">
                Отмена
              </button>
            </form>
          ))}
      </div>

      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(([label, text]) => (
          <div key={label} className="rounded-xl border border-border bg-surface-2 px-3 py-2.5">
            <dt className="text-xs text-muted">{label}</dt>
            <dd className="mt-0.5 text-xl font-semibold tabular-nums">{text}</dd>
          </div>
        ))}
      </dl>

      {limits.codes_refused_24h > 0 && (
        <p role="status" className="flex items-start gap-2 text-sm text-orange-400">
          <FiAlertTriangle className="mt-0.5 shrink-0" aria-hidden />
          Коды входа, которые почта не приняла за сутки: {nf(limits.codes_refused_24h)}. Эти люди не смогли войти по почте.
        </p>
      )}
      <p className="text-xs text-muted-2">
        {limits.last_refusal_at
          ? `Последний отказ почты — ${when(limits.last_refusal_at)}${
              limits.accepted_before_refusal != null
                ? `, за час до него она приняла писем: ${nf(limits.accepted_before_refusal)}`
                : ""
            }. `
          : ""}
        Письма рассылок за сутки: {nf(limits.sent_24h)} (предел {nf(limits.per_day)}). Меняйте число только после того, как
        лимит подняли на самом хостинге: иначе письма снова начнут пропадать.
      </p>
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
    </section>
  );
}
