"use client";

import { useCallback, useEffect, useState } from "react";
import { FiCalendar, FiRefreshCw } from "react-icons/fi";
import { fetchData } from "@/tools/fetchData";
import { CARD, Notices, Skeleton, btn, useNotices } from "../vstudio-showcase/parts";
import {
  OVERVIEW_PATH,
  PLANS_PATH,
  SETTINGS_PATH,
  errorText,
  fieldErrors,
  isSuperuserRefusal,
  parseOverview,
  planPath,
  type Overview,
} from "./subscriptionsAdmin";
import { AssumptionsCard, ModeCard, PlansCard, RecentCard, StatsCard, type SaveResult } from "./SubscriptionCards";

/**
 * Подписки в админке (ТЗ Fara 08.12.2026, C2): кому видны тарифы, допущения
 * расчёта, тарифы с маржой при полном использовании нормы, сводка и последние
 * подписки. Смотреть может любой сотрудник, менять — главный администратор.
 *
 * После каждого сохранения страница перечитывается целиком: экономика тарифов
 * считается на сервере и зависит и от цен, и от комиссии.
 */
export default function AdminSubscriptionsPage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [tick, setTick] = useState(0);
  const [loaded, setLoaded] = useState<{ tick: number; error: string | null } | null>(null);
  // Сервер отказал по роли — кнопки правки выключаем до перезагрузки.
  const [locked, setLocked] = useState(false);
  const { list, notify, close } = useNotices();

  const loading = loaded?.tick !== tick;
  const error = loading ? null : (loaded?.error ?? null);

  useEffect(() => {
    let alive = true;
    (async () => {
      const res = await fetchData<unknown>(OVERVIEW_PATH, "GET", null, true);
      if (!alive) return;
      const parsed = res.ok ? parseOverview(res.data) : null;
      if (!parsed) {
        setLoaded({
          tick,
          error: res.ok ? "Сервер ответил непонятно. Обновите страницу." : errorText(res, "Подписки не загрузились"),
        });
        return;
      }
      setOverview(parsed);
      setLoaded({ tick, error: null });
    })();
    return () => {
      alive = false;
    };
  }, [tick]);

  const send = useCallback(
    async (path: string, method: "PATCH" | "POST", body: Record<string, unknown>, okText: string): Promise<SaveResult> => {
      const res = await fetchData<unknown>(path, method, body, true);
      if (res.ok) {
        notify("ok", okText);
        setTick((t) => t + 1);
        return { ok: true };
      }
      if (isSuperuserRefusal(res)) setLocked(true);
      return { ok: false, error: errorText(res, "Не удалось сохранить"), fields: fieldErrors(res.data) };
    },
    [notify],
  );

  const saveSettings = useCallback(
    (body: Record<string, unknown>, okText: string) => send(SETTINGS_PATH, "PATCH", body, okText),
    [send],
  );
  const savePlan = useCallback(
    (planId: number | null, body: Record<string, unknown>, okText: string) =>
      planId === null ? send(PLANS_PATH, "POST", body, okText) : send(planPath(planId), "PATCH", body, okText),
    [send],
  );

  const canEdit = overview !== null && overview.canEdit !== false && !locked;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <FiCalendar className="h-5 w-5 text-accent" aria-hidden />
            <h1 className="text-2xl font-semibold">Подписки</h1>
          </div>
          <p className="mt-1 max-w-3xl text-sm text-muted">
            Тарифы на месяц и на год с недельной нормой кредитов. Здесь — кому они видны, сколько стоят и окупаются ли,
            если подписчик тратит всю норму. Всё применяется сразу после сохранения.
          </p>
        </div>
        {overview && (
          <button
            type="button"
            onClick={() => setTick((t) => t + 1)}
            disabled={loading}
            className={btn("plain")}
            aria-label="Обновить данные"
          >
            <FiRefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} aria-hidden />
            Обновить
          </button>
        )}
      </div>

      {!overview && loading && (
        <div className="space-y-4" aria-busy="true">
          <Skeleton className="h-32" />
          <Skeleton className="h-40" />
          <Skeleton className="h-96" />
        </div>
      )}

      {!overview && error && (
        <div className={`${CARD} flex flex-col items-start gap-3 p-6`}>
          <div role="alert" className="text-sm text-status-fail">
            {error}
          </div>
          <button type="button" onClick={() => setTick((t) => t + 1)} className={btn("plain", "lg")}>
            <FiRefreshCw className="h-4 w-4" aria-hidden />
            Повторить
          </button>
        </div>
      )}

      {overview && error && (
        <div role="alert" className="rounded-xl border border-status-fail/40 bg-status-fail/10 px-3 py-2 text-sm text-status-fail">
          {error} Показаны данные прошлой загрузки.
        </div>
      )}

      {overview && (
        <>
          <ModeCard overview={overview} canEdit={canEdit} onSave={saveSettings} />
          <AssumptionsCard key={overview.feePct} overview={overview} canEdit={canEdit} onSave={saveSettings} />
          <PlansCard overview={overview} canEdit={canEdit} onSave={savePlan} />
          <StatsCard overview={overview} />
          <RecentCard recent={overview.recent} />
        </>
      )}

      <Notices list={list} onClose={close} />
    </div>
  );
}
