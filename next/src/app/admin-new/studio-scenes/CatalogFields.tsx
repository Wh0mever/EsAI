"use client";

import { INPUT_LG } from "../vstudio-showcase/parts";
import TagPicker from "./TagPicker";
import { tagOptions, type TagCount, type TagIndex } from "./catalogAdmin";
import { Field, LEGEND, TEXTAREA } from "./sceneParts";
import type { Limits, SceneForm } from "./scenesAdmin";

type Props = {
  form: Pick<SceneForm, "description" | "cast" | "tagIds" | "techniqueId" | "adminNote">;
  set: (patch: Partial<SceneForm>) => void;
  index: TagIndex;
  counts: ReadonlyMap<number, TagCount>;
  limits: Limits;
  disabled?: boolean;
};

/**
 * Каталог сцены по ТЗ «300 сцен»: сюжет и персонажи (по ним ищет поиск
 * библиотеки), форматы и темы, сценарный приём и заметка для команды.
 */
export default function CatalogFields({ form, set, index, counts, limits, disabled = false }: Props) {
  return (
    <fieldset className="min-w-0 space-y-3">
      <legend className={LEGEND}>Каталог</legend>
      <Field
        label="Описание (сюжет)"
        hint="Простыми словами, что происходит: «Герой убегает от погони по крышам». По нему ищет поиск библиотеки."
      >
        <textarea
          rows={3}
          value={form.description}
          maxLength={limits.descriptionMax}
          disabled={disabled}
          onChange={(e) => set({ description: e.target.value })}
          className={TEXTAREA}
        />
      </Field>
      <Field label="Персонажи" hint="Кто в кадре: «герой и его друг», «двое детей», «кот и бабушка».">
        <input
          type="text"
          value={form.cast}
          maxLength={limits.castMax}
          disabled={disabled}
          onChange={(e) => set({ cast: e.target.value })}
          className={`${INPUT_LG} mt-1.5 block w-full`}
        />
      </Field>
      <div className="grid gap-4 lg:grid-cols-2">
        <TagPicker
          legend="Форматы"
          nodes={index.tree.format}
          index={index}
          selected={form.tagIds}
          onChange={(tagIds) => set({ tagIds })}
          counts={counts}
          disabled={disabled}
        />
        <TagPicker
          legend="Темы"
          nodes={index.tree.theme}
          index={index}
          selected={form.tagIds}
          onChange={(tagIds) => set({ tagIds })}
          counts={counts}
          disabled={disabled}
        />
      </div>
      <p className="text-xs text-muted-2">
        Сцена может стоять в нескольких рубриках, до {limits.tagsMax}. Подтема ставит и свою категорию: фильтр
        категории на сайте найдёт сцену.
      </p>
      <TechniqueSelect
        index={index}
        counts={counts}
        value={form.techniqueId}
        disabled={disabled}
        onChange={(techniqueId) => set({ techniqueId })}
        hint="Как построен сюжет: твист, неожиданный финал, ожидание/реальность… Виден только в панели."
      />
      <Field label="Заметка для админки" hint="Видна только в панели: что доснять, откуда идея, что проверить.">
        <textarea
          rows={2}
          value={form.adminNote}
          maxLength={limits.adminNoteMax}
          disabled={disabled}
          onChange={(e) => set({ adminNote: e.target.value })}
          className={TEXTAREA}
        />
      </Field>
    </fieldset>
  );
}

/** Сценарный приём: один на сцену или «без приёма». */
export function TechniqueSelect({
  index,
  value,
  onChange,
  counts,
  label = "Сценарный приём",
  emptyLabel = "Без приёма",
  hint,
  disabled = false,
}: {
  index: TagIndex;
  value: number | null;
  onChange: (id: number | null) => void;
  counts?: ReadonlyMap<number, TagCount>;
  label?: string;
  emptyLabel?: string;
  hint?: string;
  disabled?: boolean;
}) {
  const options = tagOptions(index, "technique", counts);
  return (
    <Field label={label} hint={hint}>
      <select
        value={value ?? ""}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
        className={`${INPUT_LG} mt-1.5 block w-full cursor-pointer`}
      >
        <option value="">{emptyLabel}</option>
        {options.map((option) => (
          <option key={option.id} value={option.id}>
            {option.label}
          </option>
        ))}
      </select>
    </Field>
  );
}
