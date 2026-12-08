"use client";

import { useState } from "react";
import { INPUT_LG, Switch, btn } from "../vstudio-showcase/parts";
import Dialog from "./Dialog";
import {
  KIND_LABEL,
  formFromTag,
  newTagForm,
  parentChoices,
  tagChanges,
  tagCreateBody,
  tagName,
  validateTag,
  type TagForm,
  type TagIndex,
} from "./catalogAdmin";
import { Field } from "./sceneParts";
import type { Limits, Tag, TagKind } from "./scenesAdmin";

type Props = {
  kind: TagKind;
  /** null — новая рубрика. */
  tag: Tag | null;
  /** Новая подтема — в эту категорию; null — новая категория (или приём). */
  parentId: number | null;
  index: TagIndex;
  limits: Limits;
  /** null — сохранено (окно закроется), иначе текст отказа. */
  onSubmit: (body: Record<string, unknown>) => Promise<string | null>;
  onClose: () => void;
};

/**
 * Рубрика: название на трёх языках, значок, порядок, показ и — у форматов и
 * тем — категория. Код делается из названия и потом не меняется (по нему
 * рубрику находят ссылки и импорт). Перенос подтемы в другую категорию сервер
 * сам добавляет её сценам новую категорию.
 */
export default function TagDialog({ kind, tag, parentId, index, limits, onSubmit, onClose }: Props) {
  const [form, setForm] = useState<TagForm>(() =>
    tag ? formFromTag(tag) : newTagForm(kind === "technique" ? null : parentId),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const creating = tag === null;
  const choices = parentChoices(index, kind, tag);
  const parent = form.parentId !== null ? index.byId.get(form.parentId) : undefined;
  const startParent = tag ? tag.parentId : parentId;

  const set = (patch: Partial<TagForm>) => setForm((prev) => ({ ...prev, ...patch }));

  const submit = async () => {
    if (busy) return;
    const problem = validateTag(form, limits, creating);
    if (problem) {
      setError(problem);
      return;
    }
    const body = tag ? tagChanges(tag, form, limits) : tagCreateBody(kind, form, limits);
    if (tag && Object.keys(body).length === 0) {
      onClose();
      return;
    }
    setBusy(true);
    setError(null);
    const failure = await onSubmit(body);
    setBusy(false);
    if (failure) setError(failure);
    else onClose();
  };

  const kindLabel = KIND_LABEL[kind];
  const title = tag
    ? `Рубрика «${tag.title || tag.slug}»`
    : kind === "technique"
      ? "Новый сценарный приём"
      : parent
        ? `Новая подтема в «${parent.title || parent.slug}»`
        : `Новая категория — ${kindLabel.toLowerCase()}`;
  const subtitle = tag
    ? `${kindLabel} · код: ${tag.slug}`
    : kind === "technique"
      ? "Пометка сцены для команды: на сайте приёмы не видны."
      : "Код сделается из названия и потом не меняется.";
  const moving = tag !== null && form.parentId !== startParent;

  return (
    <Dialog
      title={title}
      subtitle={subtitle}
      busy={busy}
      onClose={onClose}
      onSubmit={() => void submit()}
      error={error}
      footer={
        <>
          <button type="button" onClick={onClose} disabled={busy} className={btn("plain", "lg")}>
            Отмена
          </button>
          <button type="submit" disabled={busy} className={btn("primary", "lg")}>
            {busy ? "Сохраняю…" : creating ? "Создать" : "Сохранить"}
          </button>
        </>
      }
    >
      <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
        <Field label="Название *">
          <input
            type="text"
            value={form.title}
            maxLength={limits.tagTitleMax}
            placeholder={kind === "technique" ? "Например: Твист" : "Например: Скетчи"}
            onChange={(e) => set({ title: e.target.value })}
            className={`${INPUT_LG} mt-1.5 block w-full`}
          />
        </Field>
        <Field label="Значок">
          <input
            type="text"
            value={form.emoji}
            placeholder="🎭"
            onChange={(e) => set({ emoji: e.target.value })}
            className={`${INPUT_LG} mt-1.5 block w-full text-center`}
          />
        </Field>
        <Field label="Название (EN)">
          <input
            type="text"
            lang="en"
            value={form.titleEn}
            maxLength={limits.tagTitleMax}
            onChange={(e) => set({ titleEn: e.target.value })}
            className={`${INPUT_LG} mt-1.5 block w-full`}
          />
        </Field>
        <Field label="Порядок" hint={creating ? "Пусто — в конец" : "Меньше — раньше"}>
          <input
            type="text"
            inputMode="numeric"
            value={form.sort}
            onChange={(e) => set({ sort: e.target.value })}
            className={`${INPUT_LG} mt-1.5 block w-full tabular-nums`}
          />
        </Field>
        <Field label="Название (KG)">
          <input
            type="text"
            lang="ky"
            value={form.titleKg}
            maxLength={limits.tagTitleMax}
            onChange={(e) => set({ titleKg: e.target.value })}
            className={`${INPUT_LG} mt-1.5 block w-full`}
          />
        </Field>
      </div>
      <p className="text-xs text-muted-2">
        EN и KG заполняются вручную. Пустое поле — на этом языке сайт покажет русское название.
      </p>

      {kind !== "technique" && (
        <Field
          label="Категория"
          hint={
            choices.locked ??
            (moving
              ? "Сцены с этой рубрикой получат и новую категорию — фильтр категории их найдёт."
              : "Пусто — это категория верхнего уровня. Вложенность — один уровень.")
          }
        >
          <select
            value={form.parentId ?? ""}
            disabled={choices.locked !== null}
            onChange={(e) => set({ parentId: e.target.value ? Number(e.target.value) : null })}
            className={`${INPUT_LG} mt-1.5 block w-full cursor-pointer`}
          >
            <option value="">— это категория —</option>
            {choices.options.map((option) => (
              <option key={option.id} value={option.id}>
                {`${tagName(option)}${option.visible ? "" : " (скрыта)"}`}
              </option>
            ))}
          </select>
        </Field>
      )}

      <div>
        <Switch
          on={form.visible}
          label="Показана на сайте"
          title="Скрытая рубрика пропадает из фильтров библиотеки"
          onChange={(visible) => set({ visible })}
        />
        <p className="mt-1 text-xs text-muted-2">
          {kind === "technique"
            ? "Приёмы на сайте не видны в любом случае; скрытый приём остаётся у своих сцен."
            : "Скрытая рубрика (и подтемы скрытой категории) пропадает из фильтров библиотеки. Сцены и их разметка остаются."}
        </p>
      </div>
    </Dialog>
  );
}
