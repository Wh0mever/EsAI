"use client";

import { useId, useState } from "react";
import { FiChevronDown, FiChevronRight, FiX } from "react-icons/fi";
import { INPUT } from "../vstudio-showcase/parts";
import {
  searchTree,
  tagFullName,
  tagHidden,
  tagName,
  toggleTag,
  type TagCount,
  type TagIndex,
  type TagNode,
} from "./catalogAdmin";
import type { Tag } from "./scenesAdmin";

type Props = {
  legend: string;
  hint?: string;
  /** Категории направления с подтемами — index.tree.format, index.tree.theme или их часть. */
  nodes: readonly TagNode[];
  index: TagIndex;
  /** Отмеченные рубрики, всех направлений: пикер трогает только свои. */
  selected: readonly number[];
  onChange: (ids: number[]) => void;
  /**
   * true (форма сцены, «Добавить рубрики»): подтема ставит свою категорию, снятая
   * категория снимает подтемы — так сохранит сервер. false («Убрать рубрики») — просто отметки.
   */
  linked?: boolean;
  counts?: ReadonlyMap<number, TagCount>;
  /** Что значит число у рубрики — подсказка при наведении. */
  countTitle?: string;
  disabled?: boolean;
  /** Пусто в дереве: что сказать вместо списка. */
  empty?: string;
};

/**
 * Выбор рубрик одного направления: отмеченные — чипами сверху (крестик убирает),
 * ниже поиск и дерево «категория → подтемы» с флажками. Рубрик под три сотни —
 * дерево свёрнуто, поиск раскрывает совпавшее.
 */
export default function TagPicker({
  legend,
  hint,
  nodes,
  index,
  selected,
  onChange,
  linked = true,
  counts,
  countTitle = "Сцен с рубрикой, без архива",
  disabled = false,
  empty = "Рубрик пока нет — их заводят в блоке «Рубрики».",
}: Props) {
  const mine = new Set(selected);
  const [query, setQuery] = useState("");
  // Раскрыты сразу категории, в которых уже что-то отмечено.
  const [open, setOpen] = useState<ReadonlySet<number>>(
    () => new Set(nodes.filter((node) => node.subs.some((sub) => mine.has(sub.id))).map((node) => node.tag.id)),
  );
  const listId = useId();
  const searching = query.trim() !== "";
  const shown = searchTree(nodes, query);

  // Чипы: подтема — полным именем; категория — только если ни одна её подтема не отмечена
  // (в связанном режиме её поставила подтема, второй чип ничего не добавил бы).
  const chips: Tag[] = [];
  for (const node of nodes) {
    const subs = node.subs.filter((sub) => mine.has(sub.id));
    if (mine.has(node.tag.id) && (!linked || subs.length === 0)) chips.push(node.tag);
    chips.push(...subs);
  }

  const set = (id: number, on: boolean) => onChange(toggleTag(selected, id, on, index, linked));
  const flip = (id: number) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const box = (tag: Tag, sub: boolean) => {
    const count = counts?.get(tag.id)?.total ?? 0;
    const hidden = tagHidden(tag, index);
    return (
      <label
        className={`flex min-h-9 min-w-0 flex-1 cursor-pointer items-center gap-2 py-1 text-sm sm:min-h-8 ${
          disabled ? "cursor-not-allowed opacity-60" : ""
        }`}
      >
        <input
          type="checkbox"
          checked={mine.has(tag.id)}
          disabled={disabled}
          onChange={(e) => set(tag.id, e.currentTarget.checked)}
          className="h-4 w-4 shrink-0 cursor-pointer accent-accent"
        />
        <span className={`min-w-0 break-words ${hidden ? "text-muted" : "text-foreground"}`}>
          {sub ? tag.title || tag.slug : tagName(tag)}
        </span>
        {counts && (
          <span className="shrink-0 text-[11px] tabular-nums text-muted-2" title={countTitle}>
            {count}
          </span>
        )}
        {hidden && (
          <span className="shrink-0 text-[11px] text-muted-2" title="Скрыта: на сайте её нет среди фильтров библиотеки">
            скрыта
          </span>
        )}
      </label>
    );
  };

  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="text-sm text-muted">
        {legend}
        {chips.length > 0 && <span className="ml-2 text-xs text-muted-2">выбрано: {chips.length}</span>}
      </legend>

      {chips.length > 0 && (
        <ul className="flex flex-wrap gap-1.5" aria-label={`Отмечено: ${legend}`}>
          {chips.map((tag) => {
            const name = index.parents.has(tag.id) ? tagFullName(tag, index) : tagName(tag);
            return (
              <li key={tag.id}>
                <span className="inline-flex max-w-full items-center gap-1 rounded-lg border border-accent/40 bg-accent/10 py-0.5 pl-2 pr-0.5 text-xs text-accent">
                  <span className="min-w-0 break-words">{name}</span>
                  <button
                    type="button"
                    onClick={() => set(tag.id, false)}
                    disabled={disabled}
                    aria-label={`Убрать рубрику «${name}»`}
                    className="flex h-7 w-7 shrink-0 cursor-pointer items-center justify-center rounded-md hover:bg-accent/20 disabled:cursor-not-allowed sm:h-6 sm:w-6"
                  >
                    <FiX className="h-3.5 w-3.5" aria-hidden />
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}

      {nodes.length === 0 ? (
        <p className="text-xs text-muted-2">{empty}</p>
      ) : (
        <>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              // Enter в поиске не должен отправлять всю форму сцены, а Esc — закрывать окно.
              if (e.key === "Enter") e.preventDefault();
              if (e.key === "Escape" && query) {
                e.preventDefault();
                e.stopPropagation();
                setQuery("");
              }
            }}
            placeholder="Найти рубрику"
            aria-label={`Найти: ${legend.toLowerCase()}`}
            aria-controls={listId}
            className={`${INPUT} min-h-9 w-full`}
          />
          <div
            id={listId}
            className="max-h-72 overflow-y-auto overscroll-contain rounded-xl border border-border bg-surface-2/40 px-2 py-1"
          >
            {shown.length === 0 ? (
              <p className="px-1 py-2 text-xs text-muted-2">Ничего не нашлось.</p>
            ) : (
              <ul>
                {shown.map((node) => {
                  const expanded = searching || open.has(node.tag.id);
                  const subsId = `${listId}-${node.tag.id}`;
                  return (
                    <li key={node.tag.id}>
                      <div className="flex items-center gap-1">
                        {node.subs.length > 0 ? (
                          <button
                            type="button"
                            onClick={() => flip(node.tag.id)}
                            disabled={searching}
                            aria-expanded={expanded}
                            aria-controls={subsId}
                            aria-label={`${expanded ? "Свернуть" : "Показать"} подтемы «${node.tag.title || node.tag.slug}»`}
                            className="flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-md text-muted hover:text-foreground disabled:cursor-default sm:h-8 sm:w-8"
                          >
                            {expanded ? (
                              <FiChevronDown className="h-4 w-4" aria-hidden />
                            ) : (
                              <FiChevronRight className="h-4 w-4" aria-hidden />
                            )}
                          </button>
                        ) : (
                          <span className="w-9 shrink-0 sm:w-8" aria-hidden />
                        )}
                        {box(node.tag, false)}
                        {node.subs.length > 0 && !expanded && (
                          <span className="shrink-0 text-[11px] text-muted-2">подтем: {node.subs.length}</span>
                        )}
                      </div>
                      {expanded && node.subs.length > 0 && (
                        <ul id={subsId} className="ml-9 border-l border-border pl-2 sm:ml-8">
                          {node.subs.map((sub) => (
                            <li key={sub.id} className="flex">
                              {box(sub, true)}
                            </li>
                          ))}
                        </ul>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </>
      )}
      {hint && <p className="text-xs text-muted-2">{hint}</p>}
    </fieldset>
  );
}
