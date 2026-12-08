"use client";

import { useEffect, useState } from "react";
import { fetchData } from "@/tools/fetchData";
import { checkPath, checkQuery, parseCheck, type SceneCheck } from "./catalogAdmin";

/** Пауза после последнего нажатия: спрашиваем сервер, когда человек перестал печатать. */
const WAIT_MS = 450;

export type CheckState = {
  /** Последний ответ; пока идёт новая проверка — прошлый (fresh=false). */
  result: SceneCheck | null;
  /** Ответ — на то, что сейчас в полях. */
  fresh: boolean;
  /** Ждём паузы или ответа. */
  pending: boolean;
};

/**
 * Проверка формы сцены до сохранения (GET check/): есть ли сцены с похожим
 * названием и свободен ли код. Только предупреждает — сохранить можно и так.
 * Отказ сервера (лимит запросов, сеть) — просто без предупреждения.
 */
export function useSceneCheck(input: { title: string; slug: string; exclude: number | null; enabled: boolean }): CheckState {
  const query = input.enabled ? checkQuery(input) : "";
  const [done, setDone] = useState<{ query: string; result: SceneCheck | null } | null>(null);

  useEffect(() => {
    if (!query) return;
    let alive = true;
    const timer = setTimeout(async () => {
      const res = await fetchData<unknown>(checkPath(query), "GET", undefined, true);
      if (alive) setDone({ query, result: res.ok ? parseCheck(res.data) : null });
    }, WAIT_MS);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [query]);

  if (!query) return { result: null, fresh: false, pending: false };
  const fresh = done?.query === query;
  return { result: done?.result ?? null, fresh, pending: !fresh };
}
