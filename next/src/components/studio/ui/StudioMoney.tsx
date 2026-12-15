"use client";

import { MoneyHint } from "@/components/money/CreditMoney";
import { useCreditMoney } from "@/hooks/useCreditMoney";
import { vx } from "@/components/vstudio/ui/skin";

/**
 * Денежный эквивалент цены в мультстудии (ТЗ Fara 03.12.2026): «≈ 30–38 сом»
 * рядом с кредитами — мельче и тише их, никогда не вместо. Считает общий хук
 * useCreditMoney; здесь только показ.
 *
 * Подсказка ⓘ общая (MoneyHint), но её выноска в 240 px по центру значка
 * обрезалась бы на узкой карточке сцены (у карточки overflow-hidden) и у края
 * экрана на телефоне. Поэтому значок здесь «статичный», а выноска
 * растягивается по ширине ближайшего блока с MONEY_TIP_HOST — строки цены,
 * строки дока, низа окна — и всегда остаётся внутри него.
 */

/** Ставится на блок, по ширине которого раскрывается выноска ⓘ (строка цены, строка дока). */
export const MONEY_TIP_HOST =
  "relative [&_[role=tooltip]]:!left-0 [&_[role=tooltip]]:!right-0 [&_[role=tooltip]]:!w-auto [&_[role=tooltip]]:!max-w-none [&_[role=tooltip]]:!translate-x-0";

/** «≈ 30–38 сом» (+ ⓘ). Считать нечего — ничего не рисует. */
export default function StudioMoney({
  credits,
  prefix,
  className,
  hint = true,
}: {
  credits: number | null | undefined;
  /** разделитель перед суммой («· ») — когда сумма в одной строке с кредитами */
  prefix?: string;
  className?: string;
  /** ⓘ рядом с суммой; внутри кнопки — false (кнопка в кнопке недопустима), значок — StudioMoneyHint снаружи */
  hint?: boolean;
}) {
  const money = useCreditMoney();
  const text = money.approx(credits);
  if (!text) return null;
  return (
    <span className={vx("inline-flex items-center gap-0.5 tabular-nums", className)}>
      <span>
        {prefix}
        {text}
      </span>
      {hint && <MoneyHint text={money.hint} className="!static" />}
    </span>
  );
}

/** Одна ⓘ — когда сумма стоит внутри кнопки, а значок нужен рядом с ней. Суммы нет — нет и значка. */
export function StudioMoneyHint({ credits, className }: { credits: number | null | undefined; className?: string }) {
  const money = useCreditMoney();
  if (!money.approx(credits)) return null;
  return <MoneyHint text={money.hint} className={vx("!static shrink-0", className)} />;
}
