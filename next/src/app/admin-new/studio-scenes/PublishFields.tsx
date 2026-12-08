"use client";

import { Switch, fmtDate } from "../vstudio-showcase/parts";
import { LEGEND } from "./sceneParts";
import { blockersText, formBlockers, type Scene, type SceneForm } from "./scenesAdmin";

type Props = {
  /** null — новая сцена: она сохраняется черновиком, публикации в окне нет. */
  scene: Scene | null;
  form: Pick<SceneForm, "published" | "tested" | "archived" | "scenePrompt">;
  set: (patch: Partial<SceneForm>) => void;
  /** Ролик превью есть — на сервере или выбран к загрузке. */
  hasPreview: boolean;
  disabled?: boolean;
};

/**
 * Публикация по ТЗ «300 сцен»: ни одна сцена не публикуется без промпта,
 * превью и проверенной тестовой генерации. Чего не хватает — видно сразу, по
 * форме как она есть, а не после отказа сервера. Архив — вместо удаления.
 */
export default function PublishFields({ scene, form, set, hasPreview, disabled = false }: Props) {
  const creating = scene === null;
  const wasPublished = scene?.published ?? false;
  const blockers = formBlockers(form, hasPreview);
  const missing = blockersText(blockers);

  let note: { tone: "muted" | "wait" | "ok"; text: string } | null = null;
  if (form.archived) {
    note = {
      tone: "muted",
      text:
        scene?.stage === "archived"
          ? "Сцена в архиве: в библиотеке её нет, опубликовать её нельзя. Статистика и готовые мультфильмы сохранены. Снимите «В архиве», чтобы вернуть её."
          : "По «Сохранить» сцена уйдёт в архив и снимется с публикации. Статистика и готовые мультфильмы сохранятся; вернуть её можно в любой момент.",
    };
  } else if (blockers.length === 0) {
    note = form.published
      ? null
      : {
          tone: "ok",
          text: creating
            ? "Всё на месте — после создания сцену можно сразу опубликовать."
            : "Всё на месте — включите «Опубликована», и сцена появится в библиотеке.",
        };
  } else if (creating || !form.published) {
    note = { tone: "muted", text: `Для публикации не хватает: ${missing}.` };
  } else if (!wasPublished) {
    note = { tone: "wait", text: `Опубликовать не получится — не хватает: ${missing}.` };
  } else {
    note = {
      tone: "wait",
      text: `Опубликованной сцене не хватает: ${missing}. Пока это так, промпт и отметку теста сервер не даст поменять — восполните пробел или снимите сцену с публикации.`,
    };
  }

  const TONE = {
    muted: "border-border bg-surface-2 text-muted",
    wait: "border-status-wait/30 bg-status-wait/10 text-status-wait",
    ok: "border-status-ok/30 bg-status-ok/10 text-status-ok",
  } as const;

  return (
    <fieldset className="min-w-0 space-y-3">
      <legend className={LEGEND}>Публикация</legend>
      <label className={`flex items-start gap-2 text-sm ${disabled ? "opacity-60" : "cursor-pointer"}`}>
        <input
          type="checkbox"
          checked={form.tested}
          disabled={disabled}
          onChange={(e) => set({ tested: e.currentTarget.checked })}
          className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer accent-accent"
        />
        <span className="min-w-0">
          <span className="text-foreground">Тестовая генерация проверена</span>
          <span className="mt-0.5 block text-xs text-muted-2">
            Сцену сняли целиком с тестовым героем, и результат хороший. Без этой отметки сцену не опубликовать.
            {scene?.tested && scene.testedAt ? ` Отмечено ${fmtDate(scene.testedAt)}.` : ""}
          </span>
        </span>
      </label>

      {creating ? (
        <p className="text-xs text-muted-2">
          Новая сцена сохраняется черновиком. Опубликовать её можно после создания — когда у неё есть промпт, превью и
          отметка теста.
        </p>
      ) : (
        <div className="flex flex-wrap gap-x-6 gap-y-1">
          <Switch
            on={form.published}
            label="Опубликована"
            title={
              form.archived
                ? "Сцену из архива не опубликовать — сначала верните её"
                : "Видна в библиотеке, когда у неё есть превью и её раздел не скрыт"
            }
            disabled={disabled || form.archived}
            onChange={(published) => set({ published })}
          />
          <Switch
            on={form.archived}
            label="В архиве"
            title="Архив прячет сцену из библиотеки и снимает с публикации; статистика и мультфильмы сохраняются"
            disabled={disabled}
            onChange={(archived) => set(archived ? { archived, published: false } : { archived })}
          />
        </div>
      )}

      {note && (
        <p role="status" className={`rounded-xl border px-3 py-2 text-xs ${TONE[note.tone]}`}>
          {note.text}
        </p>
      )}
    </fieldset>
  );
}
