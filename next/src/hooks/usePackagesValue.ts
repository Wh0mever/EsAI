// next/src/hooks/usePackagesValue.ts
"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { fetchData } from "@/tools/fetchData";
import { apiLang } from "@/lib/apiLang";
import type { PkgWithValue } from "@/types/pricing";

export type UsePackagesValueResult = {
  data: PkgWithValue[];
  loading: boolean;
  error: boolean;
};

/**
 * usePackagesValue — общий хук для публичного (без авторизации) эндпоинта
 * GET /api/plans/packages/value/ (core/plans/views.py TokenPackageValueListView,
 * core/plans/credit_value.py compute_all_packages_value).
 *
 * Используется WhatsEnoughCalculator, HomePricingPreview и TopUpModal —
 * раньше каждый компонент независимо описывал тип ответа и делал свой
 * fetch с почти идентичной обработкой skeleton/ошибки; вынесено сюда без
 * изменения поведения (1:1).
 *
 * @param enabled — по умолчанию `true` (старое поведение: один fetch сразу
 * при монтировании). Компоненты, смонтированные всегда независимо от
 * видимости (напр. TopUpModal — рендерится в дереве чата постоянно, `Modal`
 * внутри просто возвращает `null` при `open=false`), должны передавать
 * `enabled={open}`, чтобы не бить публичный эндпоинт на каждой загрузке
 * чата. Fetch запускается, как только `enabled` становится `true`, и после
 * УСПЕШНОЙ загрузки не повторяется (ref-флаг) — повторные рендеры/переоткрытия
 * используют уже загруженные данные; после ошибки следующее открытие
 * пробует снова.
 */
export function usePackagesValue(enabled: boolean = true): UsePackagesValueResult {
  const [data, setData] = useState<PkgWithValue[]>([]);
  const [loading, setLoading] = useState(enabled);
  const [error, setError] = useState(false);
  // Имена и бейджи пакетов переводятся в базе, поэтому «уже загружено»
  // считается для конкретного языка: после переключения нужны новые данные.
  const { i18n } = useTranslation();
  const lang = apiLang(i18n.language);
  // Что УЖЕ загружено: язык и номер перечитывания. Ставится только при успехе:
  // раньше флаг ставился до запроса, и один сбой сети навсегда оставлял
  // TopUpModal пустым — повторного запроса не было.
  const loadedRef = useRef<string | null>(null);
  // Язык последней успешной загрузки: перечитывание тех же данных идёт тихо, без скелета.
  const langLoadedRef = useRef<string | null>(null);
  const receivedAtRef = useRef(0);
  // Акция на пакеты (core/plans/sale.py): кончилась — перечитать, сервер уже отдаёт
  // обычную цену; иначе главная до перезагрузки показывала бы зачёркнутую цену.
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const key = `${lang}#${reload}`;
    if (!enabled || loadedRef.current === key) return;
    let cancelled = false;
    const quiet = langLoadedRef.current === lang;
    if (!quiet) {
      setLoading(true);
      setError(false);
    }
    (async () => {
      try {
        const res = await fetchData<{ packages: PkgWithValue[] }>(
          `plans/packages/value/?lang=${lang}`,
          "GET",
          null,
          false
        );
        if (cancelled) return;
        const list = Array.isArray(res?.data?.packages) ? res.data!.packages : [];
        if (res?.ok && list.length) {
          const sorted = [...list].sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
          loadedRef.current = key;
          langLoadedRef.current = lang;
          receivedAtRef.current = Date.now();
          setData(sorted);
          setError(false);
        } else if (!quiet) {
          setError(true);
        }
      } catch {
        if (!cancelled && !quiet) setError(true);
      } finally {
        if (!cancelled && !quiet) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [enabled, lang, reload]);

  useEffect(() => {
    if (!enabled || !data.length) return;
    const left = data
      .map((p) => Number(p.sale?.seconds_left))
      .filter((s) => Number.isFinite(s) && s > 0);
    let timer: number | undefined;
    if (left.length) {
      const end = receivedAtRef.current + Math.min(...left) * 1000;
      // setTimeout дольше ~24,8 сут срабатывает сразу — дальние сроки дробим.
      const wait = Math.min(Math.max(0, end - Date.now()) + 500, 6 * 3600_000);
      timer = window.setTimeout(() => setReload((n) => n + 1), wait);
    }
    // Вернулись на вкладку спустя минуту — акцию могли поставить или снять в админке.
    const onVisible = () => {
      if (document.visibilityState === "visible" && Date.now() - receivedAtRef.current > 60_000) {
        setReload((n) => n + 1);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      if (timer !== undefined) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [enabled, data]);

  return { data, loading, error };
}
