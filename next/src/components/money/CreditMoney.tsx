"use client";

import clsx from "clsx";
import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { FiInfo } from "react-icons/fi";
import { useTranslation } from "react-i18next";
import { useCreditMoney } from "@/hooks/useCreditMoney";

/**
 * «≈ 30–38 сом» рядом с ценой в кредитах (ТЗ Fara 03.12.2026). Только показ:
 * списание — в кредитах.
 *
 * hint:
 *   "icon" — кнопка ⓘ с пояснением (почему диапазон / по какому тарифу) — на карточках;
 *   "text" — пояснение строкой ниже — там, где есть место (подтверждение, итог);
 *   "none" — только сумма (кнопки, тесные строки).
 * Нечего показать (нет тарифов, нет цены) — не рисует ничего.
 */
type Props = {
  credits: number | null | undefined;
  hint?: "icon" | "text" | "none";
  className?: string;
  /** разделитель перед суммой, например «· » — когда сумма идёт в одной строке с кредитами */
  prefix?: string;
};

export default function CreditMoney({ credits, hint = "icon", className, prefix }: Props) {
  const money = useCreditMoney();
  const text = money.approx(credits);
  if (!text) return null;
  if (hint === "text") {
    return (
      <span className={clsx("inline-flex flex-col", className)}>
        <span className="tabular-nums">{prefix}{text}</span>
        <span className="text-[11px] leading-snug text-muted">{money.hint}</span>
      </span>
    );
  }
  return (
    <span className={clsx("inline-flex items-center gap-1 tabular-nums", className)}>
      <span>{prefix}{text}</span>
      {hint === "icon" && <MoneyHint text={money.hint} />}
    </span>
  );
}

/**
 * Кнопка ⓘ: на компьютере — подсказка при наведении (title), по нажатию — выноска.
 * Выноска рисуется в body с position: fixed и прижимается к краям экрана: в карточках
 * с overflow-hidden и прокручиваемых панелях студий она иначе обрезалась бы.
 */
export function MoneyHint({ text, className }: { text: string; className?: string }) {
  const { t } = useTranslation("common");
  const [pos, setPos] = useState<{ left: number; top: number; above: boolean } | null>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const tip = useRef<HTMLSpanElement>(null);
  const id = useId();
  const open = pos !== null;

  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      const target = e.target as Node;
      if (btn.current?.contains(target) || tip.current?.contains(target)) return;
      setPos(null);
    };
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setPos(null);
    const drop = () => setPos(null);
    document.addEventListener("pointerdown", close);
    document.addEventListener("keydown", esc);
    window.addEventListener("resize", drop);
    window.addEventListener("scroll", drop, true);
    return () => {
      document.removeEventListener("pointerdown", close);
      document.removeEventListener("keydown", esc);
      window.removeEventListener("resize", drop);
      window.removeEventListener("scroll", drop, true);
    };
  }, [open]);

  const toggle = () => {
    if (open || !btn.current) {
      setPos(null);
      return;
    }
    const r = btn.current.getBoundingClientRect();
    const width = Math.min(240, window.innerWidth - 16);
    const left = Math.max(8, Math.min(r.left + r.width / 2 - width / 2, window.innerWidth - width - 8));
    const above = r.top > 120;
    setPos({ left, top: above ? r.top - 6 : r.bottom + 6, above });
  };

  return (
    <span className={clsx("inline-flex", className)}>
      <button
        ref={btn}
        type="button"
        aria-label={t("money.hint_label", { defaultValue: "Почему сумма примерная" })}
        aria-expanded={open}
        aria-describedby={open ? id : undefined}
        title={text}
        onClick={(e) => {
          // карточка вокруг часто сама кликабельная — подсказка её не открывает
          e.preventDefault();
          e.stopPropagation();
          toggle();
        }}
        className="inline-flex h-5 w-5 cursor-pointer items-center justify-center rounded-full text-muted hover:text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
      >
        <FiInfo className="h-3.5 w-3.5" aria-hidden />
      </button>
      {pos &&
        createPortal(
          <span
            ref={tip}
            id={id}
            role="tooltip"
            style={{
              position: "fixed",
              left: pos.left,
              top: pos.top,
              width: Math.min(240, window.innerWidth - 16),
              transform: pos.above ? "translateY(-100%)" : undefined,
            }}
            className="z-[1000] rounded-lg border border-border bg-surface px-3 py-2 text-left text-xs font-normal normal-case leading-snug tracking-normal text-foreground shadow-lg"
          >
            {text}
          </span>,
          document.body
        )}
    </span>
  );
}
