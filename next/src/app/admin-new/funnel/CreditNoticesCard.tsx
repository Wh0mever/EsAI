"use client";

import { useEffect, useState } from "react";
import { fetchData } from "@/tools/fetchData";

/**
 * «Напоминания о кредитах» в «Воронке» (ТЗ 04.12.2026): сколько увидели, закрыли,
 * перешли к пополнению — и сколько из увидевших купили в течение 7 дней, с выручкой.
 * Сервер: GET /api/manage/credit-notices/?days= (adminapi/credit_notices.py).
 */
type Count = { count: number; users: number };
type Conversion = { saw: number; clicked: number; bought: number; bought_after_click: number; revenue: Record<string, string> };
type Report = {
  days: number;
  attribution_days: number;
  events: Record<string, Count>;
  first_purchase: Conversion;
  repeat_purchase: Conversion;
};

const ROWS: { key: string; label: string }[] = [
  { key: "credits_warning_20_shown", label: "20 % — показано" },
  { key: "credits_warning_20_closed", label: "20 % — закрыли" },
  { key: "credits_warning_10_shown", label: "10 % — показано" },
  { key: "credits_warning_10_closed", label: "10 % — закрыли" },
  { key: "credits_warning_topup_click", label: "20 % / 10 % — нажали «Пополнить»" },
  { key: "credits_first_purchase_prompt_shown", label: "Первая покупка — показано" },
  { key: "credits_first_purchase_prompt_closed", label: "Первая покупка — закрыли" },
  { key: "credits_first_purchase_prompt_click", label: "Первая покупка — перешли к тарифам" },
];

const nf = new Intl.NumberFormat("ru-RU");
const money = (rev: Record<string, string>) =>
  Object.keys(rev).length
    ? Object.entries(rev)
        .map(([cur, v]) => `${nf.format(Number(v))} ${cur === "KGS" ? "сом" : cur === "RUB" ? "₽" : cur}`)
        .join(" · ")
    : "—";

export default function CreditNoticesCard({ days }: { days: number }) {
  const [data, setData] = useState<Report | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      const res = await fetchData<Report>(`manage/credit-notices/?days=${days}`, "GET", null, true);
      if (alive && res.ok && res.data) setData(res.data);
    })();
    return () => {
      alive = false;
    };
  }, [days]);

  if (!data) return null;

  const block = (title: string, c: Conversion, hint: string) => (
    <div className="rounded-xl border border-border bg-surface-2/50 p-4">
      <div className="text-sm font-semibold">{title}</div>
      <p className="mt-0.5 text-xs text-muted-2">{hint}</p>
      <dl className="mt-3 grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs text-muted">Увидели</dt>
          <dd className="text-lg font-semibold tabular-nums">{nf.format(c.saw)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Перешли</dt>
          <dd className="text-lg font-semibold tabular-nums">{nf.format(c.clicked)}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Купили</dt>
          <dd className="text-lg font-semibold tabular-nums">
            {nf.format(c.bought)}
            {c.saw > 0 && <span className="ml-1 text-xs text-muted-2">{Math.round((c.bought * 100) / c.saw)}%</span>}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-muted">Выручка</dt>
          <dd className="text-sm font-semibold tabular-nums">{money(c.revenue)}</dd>
        </div>
      </dl>
      {c.bought > 0 && (
        <p className="mt-2 text-xs text-muted-2">из купивших нажали кнопку в напоминании: {nf.format(c.bought_after_click)}</p>
      )}
    </div>
  );

  return (
    <div className="rounded-2xl border border-border bg-surface p-5">
      <h2 className="text-lg font-semibold">Напоминания о кредитах</h2>
      <p className="mt-1 max-w-3xl text-xs text-muted-2">
        Покупателям — при остатке 20 % и 10 % от баланса после пополнения; тем, кто ещё не платил, — предложение
        первой покупки, когда бесплатные кредиты кончились. «Купили» — купили в течение {data.attribution_days} дней
        после первого показа.
      </p>
      <div className="mt-4 grid grid-cols-[minmax(0,1fr)] gap-3 lg:grid-cols-2">
        {block("Первая покупка", data.first_purchase, "Те, кто ещё не платил")}
        {block("Повторное пополнение", data.repeat_purchase, "Покупатели: 20 % и 10 %")}
      </div>
      <table className="mt-4 w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-xs text-muted">
            <th className="py-2 pr-3 font-medium">Событие</th>
            <th className="py-2 pr-3 text-right font-medium">Раз</th>
            <th className="py-2 text-right font-medium">Людей</th>
          </tr>
        </thead>
        <tbody>
          {ROWS.map((r) => {
            const c = data.events[r.key] || { count: 0, users: 0 };
            return (
              <tr key={r.key} className="border-b border-border/50">
                <td className="py-1.5 pr-3 text-muted">{r.label}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums">{nf.format(c.count)}</td>
                <td className="py-1.5 text-right tabular-nums">{nf.format(c.users)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
