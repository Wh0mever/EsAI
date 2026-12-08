"use client";

import { useState } from "react";
import { FiX } from "react-icons/fi";
import { INPUT, btn } from "../vstudio-showcase/parts";
import type { BulkAction } from "./scenesAdmin";

type Props = {
  /** Выбрано среди показанных — к ним и применится действие. */
  count: number;
  /** Действия, которые умеет сервер (bulk_actions списка). */
  actions: BulkAction[];
  onRun: (action: BulkAction) => void;
  onClear: () => void;
};

/**
 * Панель действий с отмеченными сценами — прилипает к низу экрана, пока
 * листаешь список. Само действие (с выбором рубрик или приёма и итогом) — в
 * окне BulkDialog: ничего не меняется от одного случайного клика.
 */
export default function BulkBar({ count, actions, onRun, onClear }: Props) {
  const [key, setKey] = useState(actions[0]?.key ?? "");
  const action = actions.find((a) => a.key === key) ?? actions[0];

  return (
    <div
      role="region"
      aria-label="Действия с выбранными сценами"
      // mr-16 — место справа под круглую кнопку «Наверх» (BackToTop, fixed 48 px):
      // иначе она закрывала «Снять выбор».
      className="sticky bottom-3 z-20 mr-16 flex flex-wrap items-center gap-2 rounded-2xl border border-accent/40 bg-surface px-3 py-2 shadow-lg"
    >
      <span className="text-sm font-semibold tabular-nums">Выбрано: {count}</span>
      {/* На телефоне выбор действия — отдельной строкой во всю ширину (order-last): в одной
          строке со счётчиком и кнопками от «Добавить рубрики» оставалось «Доб». */}
      <div className="order-last flex min-w-0 basis-full items-center gap-2 sm:order-none sm:basis-auto">
        <select
          value={action?.key ?? ""}
          aria-label="Что сделать с выбранными сценами"
          onChange={(e) => setKey(e.target.value)}
          className={`${INPUT} min-h-9 min-w-0 flex-1 cursor-pointer sm:w-auto sm:flex-none`}
        >
          {actions.map((option) => (
            <option key={option.key} value={option.key}>
              {option.label}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => action && onRun(action)}
          disabled={!action}
          className={`${btn("primary")} min-h-9 shrink-0`}
        >
          Выполнить…
        </button>
      </div>
      <button type="button" onClick={onClear} className={`${btn()} ml-auto min-h-9`}>
        <FiX className="h-3.5 w-3.5" aria-hidden />
        Снять выбор
      </button>
    </div>
  );
}
