"use client";

import { useState } from "react";
import { fetchData } from "@/tools/fetchData";
import { btn } from "../vstudio-showcase/parts";
import { TechniqueSelect } from "./CatalogFields";
import Dialog from "./Dialog";
import TagPicker from "./TagPicker";
import {
  bulkBody,
  bulkHint,
  bulkNeed,
  bulkSummary,
  parseBulkResult,
  presentTree,
  tagCounts,
  type BulkResult,
  type TagIndex,
} from "./catalogAdmin";
import { BULK_PATH, errorText, type BulkAction, type Limits, type Scene } from "./scenesAdmin";

type Props = {
  action: BulkAction;
  /** Сцены, отмеченные в момент открытия окна: список под ним может поменяться. */
  scenes: Scene[];
  index: TagIndex;
  limits: Limits;
  /** Сервер ответил: страница ставит свежие строки и перечитывает список. */
  onApplied: (result: BulkResult) => void;
  /** Ссылка постоянная: на неё вешается Escape. */
  onClose: () => void;
};

/** Сколько названий выбранных сцен перечислить — остальные числом. */
const NAMES = 8;

/**
 * Одно действие над многими сценами (POST bulk/). Каждую сцену сервер правит
 * так же, как окно сцены, — с теми же проверками: что не прошло, вернётся в
 * «пропущено» с причиной, остальные всё равно обновятся.
 */
export default function BulkDialog({ action, scenes, index, limits, onApplied, onClose }: Props) {
  const need = bulkNeed(action.key);
  const [tagIds, setTagIds] = useState<number[]>([]);
  const [techniqueId, setTechniqueId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<BulkResult | null>(null);

  const removing = action.key === "remove_tags";
  // «Убрать» показывает только рубрики, что есть у выбранных; числа — сколько выбранных с рубрикой.
  const counts = tagCounts(scenes, true);
  const formats = removing ? presentTree(index.tree.format, counts) : index.tree.format;
  const themes = removing ? presentTree(index.tree.theme, counts) : index.tree.theme;
  const notReady =
    action.key === "publish" ? scenes.filter((s) => s.stage !== "published" && s.publishBlockers.length > 0).length : 0;
  const names = scenes.slice(0, NAMES).map((s) => `«${s.title || s.slug}»`);
  const more = scenes.length - names.length;

  const submit = async () => {
    if (busy) return;
    if (result) {
      onClose();
      return;
    }
    const built = bulkBody(
      action.key,
      scenes.map((s) => s.id),
      { tagIds, techniqueId },
      limits.tagsMax,
    );
    if ("error" in built) {
      setError(built.error);
      return;
    }
    setBusy(true);
    setError(null);
    const res = await fetchData<unknown>(BULK_PATH, "POST", built.body, true);
    setBusy(false);
    const parsed = res.ok ? parseBulkResult(res.data) : null;
    if (!parsed) {
      setError(errorText(res, "Не удалось выполнить действие"));
      return;
    }
    setResult(parsed);
    onApplied(parsed);
  };

  return (
    <Dialog
      wide={need === "tags"}
      title={action.label}
      subtitle={`Выбрано сцен: ${scenes.length}`}
      busy={busy}
      onClose={onClose}
      onSubmit={() => void submit()}
      error={error}
      footer={
        result ? (
          <button type="submit" className={btn("primary", "lg")}>
            Готово
          </button>
        ) : (
          <>
            <button type="button" onClick={onClose} disabled={busy} className={btn("plain", "lg")}>
              Отмена
            </button>
            <button type="submit" disabled={busy} className={btn("primary", "lg")}>
              {busy ? "Выполняю…" : action.label}
            </button>
          </>
        )
      }
    >
      {result ? (
        <div className="space-y-3">
          <p role="status" className="text-sm text-foreground">
            {bulkSummary(result)}
          </p>
          {result.skipped.length > 0 && (
            <div>
              <p className="text-xs text-muted-2">Пропущены — и почему:</p>
              <ul className="mt-1 max-h-64 space-y-1 overflow-y-auto text-xs">
                {result.skipped.map((skip) => (
                  <li key={skip.id}>
                    <span className="text-foreground">«{skip.title || `сцена №${skip.id}`}»</span>
                    <span className="text-muted-2"> — </span>
                    <span className="text-status-wait">{skip.reason}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <p className="text-xs text-muted-2">
            Список сцен обновлён. Отметки у сцен, что остались в списке, сохранены — можно выполнить следующее действие.
          </p>
        </div>
      ) : (
        <>
          <p className="text-sm text-muted">{bulkHint(action.key) || "Действие применится ко всем выбранным сценам."}</p>
          <p className="break-words text-xs text-muted-2">
            {names.join(", ")}
            {more > 0 ? ` и ещё ${more}` : ""}
          </p>
          {notReady > 0 && (
            <p
              role="status"
              className="rounded-xl border border-status-wait/30 bg-status-wait/10 px-3 py-2 text-xs text-status-wait"
            >
              Не готовы к публикации: {notReady} — сервер их пропустит и напишет, чего не хватает.
            </p>
          )}
          {need === "tags" && (
            <div className="grid gap-4 lg:grid-cols-2">
              <TagPicker
                legend="Форматы"
                nodes={formats}
                index={index}
                selected={tagIds}
                onChange={setTagIds}
                linked={!removing}
                counts={counts}
                countTitle="Сколько выбранных сцен уже с этой рубрикой"
                empty={removing ? "У выбранных сцен нет форматов." : undefined}
              />
              <TagPicker
                legend="Темы"
                nodes={themes}
                index={index}
                selected={tagIds}
                onChange={setTagIds}
                linked={!removing}
                counts={counts}
                countTitle="Сколько выбранных сцен уже с этой рубрикой"
                empty={removing ? "У выбранных сцен нет тем." : undefined}
              />
            </div>
          )}
          {need === "technique" && (
            <TechniqueSelect
              index={index}
              value={techniqueId}
              onChange={setTechniqueId}
              emptyLabel="Без приёма — убрать приём"
            />
          )}
        </>
      )}
    </Dialog>
  );
}
