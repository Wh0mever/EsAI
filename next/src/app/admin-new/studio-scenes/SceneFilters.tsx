"use client";

import { FiRefreshCw } from "react-icons/fi";
import { INPUT, btn } from "../vstudio-showcase/parts";
import { tagOptions, type TagCount, type TagIndex } from "./catalogAdmin";
import { ChipGroup } from "./sceneParts";
import {
  SCENE_SORTS,
  filtersActive,
  sectionOption,
  type AudienceOption,
  type Filters,
  type SceneSort,
  type Section,
  type StageCounts,
  type StageFilter,
  type StageOption,
  type Tri,
} from "./scenesAdmin";

type Props = {
  filters: Filters;
  onChange: (patch: Partial<Filters>) => void;
  onReset: () => void;
  sort: SceneSort;
  onSort: (sort: SceneSort) => void;
  sections: Section[];
  audiences: AudienceOption[];
  stages: StageOption[];
  stageCounts: StageCounts;
  index: TagIndex;
  tagCounts: ReadonlyMap<number, TagCount>;
  loading: boolean;
  onReload: () => void;
};

const TRI_PICK: { key: Tri; label: string }[] = [
  { key: "all", label: "Все" },
  { key: "yes", label: "«Выбор EsAI»" },
  { key: "no", label: "Без «Выбора»" },
];

const SELECT = `${INPUT} min-h-9 max-w-full cursor-pointer`;

/** Число в значение фильтра: «all», «none»/«untagged» или номер. */
function pickValue<T extends string>(raw: string, words: readonly T[]): T | number {
  const word = words.find((w) => w === raw);
  return word ?? Number(raw);
}

/**
 * Фильтры списка сцен — те же, что понимает сервер (panel.filter_scenes), и
 * выгрузка отдаёт ровно показанное. Этап по умолчанию — всё, кроме архива.
 */
export default function SceneFilters({
  filters,
  onChange,
  onReset,
  sort,
  onSort,
  sections,
  audiences,
  stages,
  stageCounts,
  index,
  tagCounts,
  loading,
  onReload,
}: Props) {
  const stageOptions: { key: StageFilter; label: string }[] = [
    { key: "active", label: `Без архива · ${stageCounts.active}` },
    ...stages.map((stage) => ({ key: stage.key, label: `${stage.label} · ${stageCounts[stage.key]}` })),
    { key: "all", label: `Все · ${stageCounts.all}` },
  ];
  const formats = tagOptions(index, "format", tagCounts);
  const themes = tagOptions(index, "theme", tagCounts);
  const techniques = tagOptions(index, "technique", tagCounts);

  return (
    <div className="flex flex-col gap-2">
      <ChipGroup<StageFilter>
        label="Этап"
        options={stageOptions}
        value={filters.stage}
        onChange={(stage) => onChange({ stage })}
      />
      <div className="flex flex-wrap items-center gap-2">
        <select
          value={String(filters.section)}
          aria-label="Раздел"
          onChange={(e) => onChange({ section: pickValue(e.target.value, ["all", "none"] as const) })}
          className={SELECT}
        >
          <option value="all">Все разделы</option>
          {sections.map((section) => (
            <option key={section.id} value={section.id}>
              {sectionOption(section)}
            </option>
          ))}
          <option value="none">Без раздела</option>
        </select>
        <select
          value={String(filters.tag)}
          aria-label="Рубрика"
          onChange={(e) => onChange({ tag: pickValue(e.target.value, ["all", "untagged"] as const) })}
          className={`${SELECT} sm:max-w-72`}
        >
          <option value="all">Все рубрики</option>
          <option value="untagged">Без рубрик</option>
          {formats.length > 0 && (
            <optgroup label="Форматы">
              {formats.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </optgroup>
          )}
          {themes.length > 0 && (
            <optgroup label="Темы">
              {themes.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.label}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        <select
          value={String(filters.technique)}
          aria-label="Сценарный приём"
          onChange={(e) =>
            onChange({ technique: pickValue(e.target.value, ["all", "none"] as const) })
          }
          className={SELECT}
        >
          <option value="all">Любой приём</option>
          <option value="none">Без приёма</option>
          {techniques.map((option) => (
            <option key={option.id} value={option.id}>
              {option.label}
            </option>
          ))}
        </select>
        <select
          value={sort}
          aria-label="Порядок списка"
          onChange={(e) => onSort(SCENE_SORTS.find((s) => s.key === e.target.value)?.key ?? "order")}
          className={SELECT}
        >
          {SCENE_SORTS.map((option) => (
            <option key={option.key} value={option.key}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <ChipGroup<Filters["audience"]>
          label="Для кого"
          options={[{ key: "all", label: "Все" }, ...audiences]}
          value={filters.audience}
          onChange={(audience) => onChange({ audience })}
        />
        <span className="mx-1 hidden h-5 w-px bg-border sm:inline-block" aria-hidden />
        <ChipGroup label="«Выбор EsAI»" options={TRI_PICK} value={filters.pick} onChange={(pick) => onChange({ pick })} />
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <input
          type="search"
          value={filters.q}
          onChange={(e) => onChange({ q: e.target.value })}
          placeholder="название, код, описание, персонажи или промпт"
          aria-label="Поиск по сценам"
          maxLength={200}
          className={`${INPUT} min-h-9 min-w-0 flex-1 sm:w-96 sm:flex-none`}
        />
        {filtersActive(filters) && (
          <button type="button" onClick={onReset} className={`${btn()} min-h-9`}>
            Сбросить фильтры
          </button>
        )}
        <button type="button" onClick={onReload} disabled={loading} className={`${btn()} min-h-9`}>
          <FiRefreshCw className={`h-3.5 w-3.5 ${loading ? "motion-safe:animate-spin" : ""}`} aria-hidden />
          Обновить
        </button>
      </div>
    </div>
  );
}
