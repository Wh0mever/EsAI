"use client";

import { FiExternalLink } from "react-icons/fi";
import { sceneLink } from "./scenesAdmin";
import type { CheckState } from "./useSceneCheck";

/**
 * Сцены с тем же или похожим названием (ТЗ «300 сцен», п. 7): только
 * предупреждение — сцены не объединяются, сохранить можно и так. Ссылка
 * открывает похожую сцену в новой вкладке: набранное в окне не пропадёт.
 */
export function SimilarScenes({ check }: { check: CheckState }) {
  const similar = check.result?.similar ?? [];
  if (similar.length === 0) return null;
  const same = similar.some((s) => s.same);
  return (
    <div
      role="status"
      className={`rounded-xl border border-status-wait/30 bg-status-wait/10 px-3 py-2 text-xs text-status-wait transition-opacity ${
        check.fresh ? "" : "opacity-60"
      }`}
    >
      <p>
        {same ? "Сцена с таким названием уже есть" : "Похожие сцены"} — проверьте, не повтор ли это. Сохранить можно и
        так.
      </p>
      <ul className="mt-1.5 space-y-1">
        {similar.map((s) => (
          <li key={s.id} className="flex flex-wrap items-baseline gap-x-2">
            <a
              href={sceneLink(s.id)}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 font-medium underline underline-offset-2 hover:text-foreground"
            >
              «{s.title || s.slug}»
              <FiExternalLink className="h-3 w-3" aria-hidden />
              <span className="sr-only">(откроется в новой вкладке)</span>
            </a>
            <span className="font-mono text-muted-2">{s.slug}</span>
            {s.archived && <span className="text-muted-2">в архиве</span>}
            {s.same && <span className="text-muted-2">то же название</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Свободен ли код новой сцены — ответ сервера на то, что набрано сейчас. */
export function SlugStatus({ check, slug }: { check: CheckState; slug: string }) {
  if (!slug.trim()) return null;
  if (check.pending) return <p className="text-xs text-muted-2">Проверяю код…</p>;
  const status = check.fresh ? (check.result?.slug ?? null) : null;
  if (!status) return null;
  return status.ok ? (
    <p className="text-xs text-status-ok">Код свободен.</p>
  ) : (
    <p role="alert" className="text-xs text-status-fail">
      {status.error || "Этот код не подходит"}
    </p>
  );
}
