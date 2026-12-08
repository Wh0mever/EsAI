"use client";

import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { FiChevronDown, FiSearch, FiX } from "react-icons/fi";
import { EDGE_FADE, useEdgeFade } from "@/components/vstudio/home/strip/useEdgeFade";
import { VS_BTN_LINK, VS_FOCUS, VS_INPUT, VS_PILL_ON, vx } from "@/components/vstudio/ui/skin";
import { CS_CHIP } from "../ui/cartoonSkin";
import {
  DIRECTIONS,
  NO_FILTER,
  QUERY_MAX,
  activeChips,
  isFiltered,
  removeChip,
  setCollection,
  setQuery,
  toggleCat,
  toggleSub,
  type ActiveChip,
  type CatalogFilter,
  type Direction,
  type Taxonomy,
} from "./catalogFilter";

/** Сколько сцен даст каждая рубрика при остальных фильтрах (по направлениям). */
export type CatalogFacets = Record<Direction, Record<string, number>>;

export type CatalogFiltersProps = {
  taxonomy: Taxonomy;
  filter: CatalogFilter;
  facets: CatalogFacets;
  /** Сколько сцен в выдаче при нынешних фильтрах. */
  found: number;
  hasPopular: boolean;
  hasPicks: boolean;
  onFilter: (f: CatalogFilter) => void;
};

/** Лента чипов: на телефоне одной строкой с прокруткой и мягкими краями, с 640 px — строками. */
function ChipRow({ label, children }: { label: string; children: ReactNode }) {
  const { attach, fade } = useEdgeFade<HTMLDivElement>();
  return (
    // Поля по вертикали — чтобы лента не срезала кольцо фокуса и зону нажатия.
    <div
      ref={attach}
      role="group"
      aria-label={label}
      className={vx("vs-noscroll -mx-4 overflow-x-auto px-4 py-1 sm:mx-0 sm:overflow-visible sm:px-0", EDGE_FADE[fade])}
    >
      <ul className="flex w-max items-center gap-2 sm:w-auto sm:flex-wrap">{children}</ul>
    </div>
  );
}

/**
 * Чип ленты. pressed — переключатель (рубрика, подборка: aria-pressed);
 * у кнопки направления вместо него aria-expanded, у «снять фильтр» — ни того ни другого.
 */
function Chip({ on, pressed, onClick, children, ...aria }: {
  on?: boolean;
  pressed?: boolean;
  onClick: () => void;
  children: ReactNode;
  "aria-expanded"?: boolean;
  "aria-controls"?: string;
  "aria-label"?: string;
}) {
  return (
    <li className="flex">
      <button
        type="button"
        onClick={onClick}
        aria-pressed={pressed}
        {...aria}
        className={vx(CS_CHIP, (on ?? pressed) && VS_PILL_ON)}
      >
        {children}
      </button>
    </li>
  );
}

/**
 * Каталог сцен по ТЗ «300 сцен»: поиск, подборки (Популярное, Выбор EsAI, Все
 * сцены) и два независимых направления — форматы и темы. Категории направления
 * открываются по кнопке, подтемы — у выбранных категорий: всё сразу на экран не
 * вываливается. Ниже — что выбрано, сколько нашлось и как снять по одному.
 */
export default function CatalogFilters({
  taxonomy,
  filter,
  facets,
  found,
  hasPopular,
  hasPicks,
  onFilter,
}: CatalogFiltersProps) {
  const { t } = useTranslation("common");
  const [open, setOpen] = useState<Direction | null>(null);
  const panelId = useId();
  const searchId = useId();
  const filtered = isFiltered(filter);
  const chips = activeChips(filter, taxonomy);

  const dirTitle = (d: Direction) =>
    d === "formats"
      ? t("studio_ui.lib_formats", { defaultValue: "Форматы" })
      : t("studio_ui.lib_themes", { defaultValue: "Темы" });

  // Рубрика, которая привела бы в пустоту, не показывается; выбранная — всегда (её надо уметь снять).
  const count = (d: Direction, slug: string) => facets[d][slug] ?? 0;
  const dirs = DIRECTIONS.filter((d) => taxonomy[d].length > 0);
  const cats = open ? taxonomy[open].filter((c) => count(open, c.slug) > 0 || filter[open].some((x) => x.cat === c.slug)) : [];
  const subRows = open
    ? filter[open].flatMap(({ cat, subs }) => {
        const node = taxonomy[open].find((c) => c.slug === cat);
        const list = (node?.subs ?? []).filter((s) => count(open, s.slug) > 0 || subs.includes(s.slug));
        return node && list.length ? [{ node, list, subs }] : [];
      })
    : [];

  const chipText = (c: ActiveChip): { emoji: string; label: string } => {
    switch (c.kind) {
      case "collection":
        return c.collection === "popular"
          ? { emoji: "🔥", label: t("studio_ui.cat_popular") }
          : { emoji: "⭐", label: t("studio_ui.cat_pick") };
      case "q":
        return { emoji: "", label: t("studio_ui.lib_query_chip", { defaultValue: "«{{q}}»", q: c.label }) };
      default:
        return { emoji: c.emoji, label: c.label };
    }
  };

  return (
    <div className="mt-5 grid gap-2">
      {/* Живой регион всегда на странице: регион, который появляется вместе с текстом,
          читалки обычно не озвучивают (первый фильтр проходил молча). Меняется только текст —
          и после «Сбросить» он называет, сколько сцен теперь показано. */}
      <p role="status" className="sr-only">
        {t("studio_ui.lib_found", { defaultValue: "Найдено сцен: {{count}}", count: found })}
      </p>
      <div className="relative">
        <label htmlFor={searchId} className="sr-only">
          {t("studio_ui.lib_search", { defaultValue: "Поиск по сценам" })}
        </label>
        <FiSearch aria-hidden className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-muted-2" />
        <input
          id={searchId}
          type="search"
          enterKeyHint="search"
          autoComplete="off"
          spellCheck={false}
          maxLength={QUERY_MAX}
          value={filter.q}
          onChange={(e) => onFilter(setQuery(filter, e.target.value))}
          placeholder={t("studio_ui.lib_search_ph", { defaultValue: "Найти сцену: свидание, офис, крыша…" })}
          // Свой крестик вместо браузерного: тот разный в каждом движке и мелкий для пальца.
          className={vx(VS_INPUT, "pl-10 pr-11 max-sm:text-base [&::-webkit-search-cancel-button]:appearance-none")}
        />
        {filter.q && (
          <button
            type="button"
            onClick={() => onFilter(setQuery(filter, ""))}
            aria-label={t("studio_ui.lib_search_clear", { defaultValue: "Очистить поиск" })}
            className={vx(
              "absolute right-0.5 top-1/2 grid size-10 -translate-y-1/2 cursor-pointer place-items-center rounded-full text-muted-2 transition-colors hover:text-foreground",
              VS_FOCUS,
            )}
          >
            <FiX aria-hidden />
          </button>
        )}
      </div>

      <ChipRow label={t("studio_ui.lib_collections", { defaultValue: "Подборки и рубрики" })}>
        {hasPopular && (
          <Chip pressed={filter.collection === "popular"} onClick={() => onFilter(setCollection(filter, "popular"))}>
            <span aria-hidden>🔥</span>
            {t("studio_ui.cat_popular")}
          </Chip>
        )}
        {hasPicks && (
          <Chip pressed={filter.collection === "pick"} onClick={() => onFilter(setCollection(filter, "pick"))}>
            <span aria-hidden>⭐</span>
            {t("studio_ui.cat_pick")}
          </Chip>
        )}
        <Chip pressed={!filtered} onClick={() => onFilter(NO_FILTER)}>
          <span aria-hidden>🎞</span>
          {t("studio_ui.lib_all_scenes", { defaultValue: "Все сцены" })}
        </Chip>
        {dirs.length > 0 && <li aria-hidden className="mx-0.5 h-5 w-px shrink-0 bg-vs-ink/15" />}
        {dirs.map((d) => {
          const picked = filter[d].length;
          return (
            <Chip
              key={d}
              on={open === d || picked > 0}
              onClick={() => setOpen(open === d ? null : d)}
              aria-expanded={open === d}
              aria-controls={open === d ? panelId : undefined}
            >
              {dirTitle(d)}
              {picked > 0 && <span className="tabular-nums">· {picked}</span>}
              <FiChevronDown
                aria-hidden
                className={vx("shrink-0 transition-transform motion-reduce:transition-none", open === d && "rotate-180")}
              />
            </Chip>
          );
        })}
      </ChipRow>

      {open && (
        <div id={panelId} className="grid gap-1">
          {cats.length > 0 ? (
            <ChipRow label={t("studio_ui.lib_dir_pick", { defaultValue: "{{dir}}: можно выбрать несколько", dir: dirTitle(open) })}>
              {cats.map((c) => (
                <Chip
                  key={c.slug}
                  pressed={filter[open].some((x) => x.cat === c.slug)}
                  onClick={() => onFilter(toggleCat(filter, open, c.slug))}
                >
                  {c.emoji && <span aria-hidden>{c.emoji}</span>}
                  {c.title}
                </Chip>
              ))}
            </ChipRow>
          ) : (
            <p className="py-1 text-sm text-muted">
              {t("studio_ui.lib_dir_empty", { defaultValue: "С такими фильтрами здесь выбрать нечего" })}
            </p>
          )}
          {subRows.map(({ node, list, subs }) => (
            <ChipRow key={node.slug} label={t("studio_ui.lib_subs_of", { defaultValue: "{{name}}: уточните", name: node.title })}>
              <li aria-hidden className="shrink-0 pr-0.5 text-xs font-medium text-muted-2">
                {node.title}:
              </li>
              {list.map((s) => (
                <Chip key={s.slug} pressed={subs.includes(s.slug)} onClick={() => onFilter(toggleSub(filter, open, node.slug, s.slug))}>
                  {s.title}
                </Chip>
              ))}
            </ChipRow>
          ))}
        </div>
      )}

      {filtered && (
        <div className="grid gap-1">
          <div className="flex flex-wrap items-center gap-x-3">
            <p className="text-sm font-medium tabular-nums text-foreground">
              {t("studio_ui.lib_found", { defaultValue: "Найдено сцен: {{count}}", count: found })}
            </p>
            <button type="button" onClick={() => onFilter(NO_FILTER)} className={vx(VS_BTN_LINK, "!px-0 !text-vs-accent")}>
              {t("studio_ui.lib_reset", { defaultValue: "Сбросить" })}
            </button>
          </div>
          <ChipRow label={t("studio_ui.lib_active", { defaultValue: "Выбранные фильтры" })}>
            {chips.map((c) => {
              const { emoji, label } = chipText(c);
              return (
                <Chip
                  key={c.key}
                  onClick={() => onFilter(removeChip(filter, c))}
                  aria-label={t("studio_ui.lib_remove_filter", { defaultValue: "Убрать фильтр «{{name}}»", name: label })}
                >
                  {emoji && <span aria-hidden>{emoji}</span>}
                  <span className="max-w-[16rem] truncate">{label}</span>
                  <FiX aria-hidden className="shrink-0 text-muted-2" />
                </Chip>
              );
            })}
          </ChipRow>
        </div>
      )}
    </div>
  );
}
