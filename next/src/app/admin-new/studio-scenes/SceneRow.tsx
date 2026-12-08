"use client";

import { FiArchive, FiEdit2, FiRefreshCw, FiRotateCcw, FiTrash2 } from "react-icons/fi";
import { Badge, CARD, Switch, btn } from "../vstudio-showcase/parts";
import { sceneTagGroups, tagHidden, tagName, type TagIndex } from "./catalogAdmin";
import { ScenePreview } from "./sceneParts";
import {
  blockersText,
  missingLangs,
  previewLabel,
  stageLabel,
  stateLabel,
  type AudienceOption,
  type Scene,
  type Tag,
} from "./scenesAdmin";

type Props = {
  scene: Scene;
  audiences: AudienceOption[];
  index: TagIndex;
  /** Запрос по этой сцене в пути — её поля ждут ответа. */
  busy: boolean;
  /** Отмечена для массового действия. */
  selected: boolean;
  onSelect: (scene: Scene, on: boolean) => void;
  onPublish: (scene: Scene, published: boolean) => void;
  onPick: (scene: Scene, pick: boolean) => void;
  /** Порядок, как его набрали; проверка — у страницы. false — не принят: поле вернёт прежний. */
  onSort: (scene: Scene, typed: string) => boolean;
  onRebuild: (scene: Scene) => void;
  onEdit: (scene: Scene) => void;
  onArchive: (scene: Scene, archived: boolean) => void;
  onDelete: (scene: Scene) => void;
};

/** Рубрика в строке: скрытая с сайта — приглушена и с пояснением. */
function TagChip({ tag, index, children }: { tag: Tag; index: TagIndex; children: string }) {
  const hidden = tagHidden(tag, index);
  return (
    <span
      title={hidden ? "Рубрика скрыта — на сайте её нет среди фильтров" : undefined}
      className={`inline-flex max-w-full items-center rounded-md border border-border px-1.5 py-0.5 text-[11px] ${
        hidden ? "text-muted-2 line-through decoration-muted-2/60" : "text-muted"
      }`}
    >
      <span className="min-w-0 break-words">{children}</span>
    </span>
  );
}

/**
 * Сцена в списке: этап, что видят посетители, каталог (рубрики, приём,
 * описание) и быстрые правки — публикация, «Выбор EsAI», порядок, архив.
 */
export default function SceneRow({
  scene,
  audiences,
  index,
  busy,
  selected,
  onSelect,
  onPublish,
  onPick,
  onSort,
  onRebuild,
  onEdit,
  onArchive,
  onDelete,
}: Props) {
  const stage = stageLabel(scene);
  const state = stateLabel(scene);
  const preview = previewLabel(scene.preview);
  const langs = missingLangs(scene);
  const archived = scene.stage === "archived";
  const audience = audiences.find((option) => option.key === scene.audience)?.label ?? scene.audience;
  const facts = [
    audience,
    scene.aspect,
    `${scene.duration} с`,
    scene.credits !== null ? `${scene.credits} кр` : "",
    scene.usedIn > 0 ? `в мультфильмах: ${scene.usedIn}` : "",
  ].filter(Boolean);
  const groups = [...sceneTagGroups(scene.tagIds, index, "format"), ...sceneTagGroups(scene.tagIds, index, "theme")];
  const technique = scene.techniqueId !== null ? (index.byId.get(scene.techniqueId) ?? null) : null;
  // Публиковать черновик бессмысленно — сервер откажет; снять с публикации можно всегда.
  const cannotPublish = !scene.published && scene.publishBlockers.length > 0;

  const commitSort = (field: HTMLInputElement) => {
    const typed = field.value.trim();
    if (typed === String(scene.sort)) return;
    // Пустое поле — не «нулевое место», а «передумал».
    if (typed === "" || !onSort(scene, typed)) field.value = String(scene.sort);
  };

  return (
    <li
      className={`${CARD} flex flex-col gap-3 p-3 sm:flex-row sm:items-start ${selected ? "border-accent/60" : ""}`}
    >
      <ScenePreview
        preview={scene.preview}
        className={`shrink-0 rounded-xl sm:w-56 ${scene.state === "live" ? "" : "opacity-70"}`}
      />

      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex flex-wrap items-start gap-2">
          <input
            type="checkbox"
            checked={selected}
            onChange={(e) => onSelect(scene, e.currentTarget.checked)}
            aria-label={`Выбрать сцену «${scene.title}»`}
            className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer accent-accent"
          />
          <div className="min-w-0 flex-1 basis-48">
            <div className="break-words text-sm font-semibold text-foreground">{scene.title}</div>
            {scene.subtitle && <div className="break-words text-xs text-muted">{scene.subtitle}</div>}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge tone={stage.tone} title={stage.title}>
              {stage.label}
            </Badge>
            {/* Опубликована, но не видна — этап этого не скажет. */}
            {(scene.state === "no_preview" || scene.state === "section_hidden") && (
              <Badge tone={state.tone} title={state.title}>
                {state.label}
              </Badge>
            )}
            {preview && (
              <Badge tone={preview.tone} title={preview.title}>
                {preview.label}
              </Badge>
            )}
            {scene.pick && (
              <Badge tone="accent" title="Стоит в подборке наверху библиотеки">
                Выбор EsAI
              </Badge>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-2">
          <span className="font-mono" title="Код сцены — по нему её находят «Популярное» и сохранённые ленты">
            {scene.slug}
          </span>
          <span aria-hidden>·</span>
          <span>{facts.join(" · ")}</span>
          <span aria-hidden>·</span>
          <span title="Успешных запусков: сцену сняли до конца. По ним — вкладка «Популярное»" className="tabular-nums">
            Запусков: {scene.usageCount}
          </span>
          {langs.length > 0 && (
            <span
              className="rounded border border-border px-1"
              title="Нет перевода — на этих языках сайт покажет русский текст"
            >
              нет {langs.join(", ")}
            </span>
          )}
        </div>

        {(groups.length > 0 || technique) && (
          <div className="flex flex-wrap items-center gap-1" aria-label="Рубрики сцены">
            {groups.map((group) => (
              <TagChip key={group.category.id} tag={group.category} index={index}>
                {group.subs.length
                  ? `${tagName(group.category)}: ${group.subs.map((sub) => sub.title || sub.slug).join(", ")}`
                  : tagName(group.category)}
              </TagChip>
            ))}
            {technique && (
              <span
                title="Сценарный приём — виден только в панели"
                className="inline-flex items-center rounded-md border border-dashed border-border px-1.5 py-0.5 text-[11px] text-muted"
              >
                приём: {technique.title || technique.slug}
              </span>
            )}
          </div>
        )}
        {groups.length === 0 && !technique && <div className="text-[11px] text-muted-2">Без рубрик</div>}

        {(scene.description || scene.cast) && (
          <p className="line-clamp-2 break-words text-xs text-muted" title={scene.description || undefined}>
            {scene.description}
            {scene.cast ? (
              <span className="text-muted-2">
                {scene.description ? " · " : ""}в кадре: {scene.cast}
              </span>
            ) : null}
          </p>
        )}
        {scene.scenePrompt && (
          <p
            lang="en"
            className={`${scene.description ? "line-clamp-1" : "line-clamp-2"} break-words text-xs text-muted-2`}
            title={scene.scenePrompt}
          >
            {scene.scenePrompt}
          </p>
        )}

        {scene.stage === "draft" && scene.publishBlockers.length > 0 && (
          <p className="text-[11px] text-status-wait">Для публикации не хватает: {blockersText(scene.publishBlockers)}.</p>
        )}
        {scene.adminNote && (
          <p className="line-clamp-1 break-words text-[11px] italic text-muted-2" title={scene.adminNote}>
            Заметка: {scene.adminNote}
          </p>
        )}

        <div className="mt-auto flex flex-wrap items-center gap-x-4 gap-y-2">
          <label className="inline-flex items-center gap-2 text-xs text-muted">
            Порядок
            {/* key: ответ сервера (или откат после отказа) заменяет то, что набрано в поле. */}
            <input
              key={scene.sort}
              defaultValue={scene.sort}
              inputMode="numeric"
              disabled={busy}
              title="Меньше — выше в разделе. Enter — сохранить, Esc — отменить"
              onFocus={(e) => e.currentTarget.select()}
              onBlur={(e) => commitSort(e.currentTarget)}
              onKeyDown={(e) => {
                if (e.key === "Enter") e.currentTarget.blur();
                if (e.key === "Escape") {
                  e.currentTarget.value = String(scene.sort);
                  e.currentTarget.blur();
                }
              }}
              className="h-9 w-20 rounded-lg border border-border bg-surface-2 px-2 text-center text-sm tabular-nums text-foreground outline-none focus:border-accent disabled:opacity-60 sm:h-8"
            />
          </label>
          {!archived && (
            <Switch
              on={scene.published}
              label="Опубликована"
              title={
                cannotPublish
                  ? `Для публикации не хватает: ${blockersText(scene.publishBlockers)}`
                  : "Видна в библиотеке, когда у неё есть превью и её раздел не скрыт"
              }
              disabled={busy || cannotPublish}
              onChange={(published) => onPublish(scene, published)}
            />
          )}
          <Switch
            on={scene.pick}
            label="«Выбор EsAI»"
            title="Подборка наверху библиотеки"
            disabled={busy}
            onChange={(pick) => onPick(scene, pick)}
          />
          <div className="flex flex-wrap gap-2 sm:ml-auto">
            {scene.preview.state === "partial" && (
              <button type="button" onClick={() => onRebuild(scene)} disabled={busy} className={btn()}>
                <FiRefreshCw className="h-3.5 w-3.5" aria-hidden />
                Пересобрать
              </button>
            )}
            <button type="button" onClick={() => onEdit(scene)} disabled={busy} className={`${btn()} min-h-9`}>
              <FiEdit2 className="h-3.5 w-3.5" aria-hidden />
              Изменить
            </button>
            {archived ? (
              <button
                type="button"
                onClick={() => onArchive(scene, false)}
                disabled={busy}
                title="Вернуть сцену из архива — она вернётся неопубликованной"
                className={`${btn()} min-h-9`}
              >
                <FiRotateCcw className="h-3.5 w-3.5" aria-hidden />
                Вернуть из архива
              </button>
            ) : (
              <button
                type="button"
                onClick={() => onArchive(scene, true)}
                disabled={busy}
                title="Убрать из библиотеки, сохранив статистику и готовые мультфильмы"
                className={`${btn()} min-h-9`}
              >
                <FiArchive className="h-3.5 w-3.5" aria-hidden />В архив
              </button>
            )}
            {/* Взятую сцену кнопка не прячет: нажатие объяснит, почему нельзя и что делать вместо. */}
            <button
              type="button"
              onClick={() => onDelete(scene)}
              disabled={busy}
              title={
                scene.canDelete
                  ? "Удалить сцену насовсем"
                  : `Сцену уже взяли в мультфильмы (${scene.usedIn}) — удалить нельзя. Уберите её в архив`
              }
              className={`${btn("danger")} min-h-9`}
            >
              <FiTrash2 className="h-3.5 w-3.5" aria-hidden />
              Удалить
            </button>
          </div>
        </div>
      </div>
    </li>
  );
}
