"use client";

import { useId, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { FiCheck, FiFilm, FiX } from "react-icons/fi";
import { HOME_CARD, HOME_CARD_ON } from "@/components/vstudio/home/tools/cardSkin";
import { useOnScreen } from "@/components/vstudio/home/tools/useOnScreen";
import { VS_CARD, VS_FOCUS, VS_PILL_ON, vx } from "@/components/vstudio/ui/skin";
import type { StudioCharacter } from "../CharacterPicker";
import { CS_SKELETON, CS_STRIP } from "../ui/cartoonSkin";

/**
 * Сетка ленты героев: две строки, растёт вбок. «Загрузить своего» и «Нарисовать по описанию»
 * стоят столбиком в первой колонке, герой занимает обе строки. Так на телефоне рядом с
 * действиями целиком виден первый герой со своей кнопкой, а не её край.
 */
export const HERO_GRID = "grid w-max grid-flow-col grid-rows-2 gap-2.5 sm:gap-3";

/**
 * Ячейки ленты. Ширина — у ячейки, а не у кнопки: в HOME_CARD уже стоят w-full h-full.
 * flex — чтобы карточка тянулась на высоту ряда. Герою нужно не меньше 132 px: в две строки
 * встаёт «Посмотреть героя в сцене» и такая же кнопка на en и kg.
 */
export const HERO_ACTION_ITEM = "relative flex w-[96px] snap-start md:w-[112px]";
export const HERO_ITEM = "relative row-span-2 flex w-[132px] snap-start md:w-[140px]";

const CARD_BODY = "gap-1.5 p-1.5";

/** Карточка героя — не кнопка, а рамка: внутри две кнопки, «выбрать» и «посмотреть в сцене». */
const HERO_CARD = vx(VS_CARD, "vs-card-hover vs-sheen flex h-full w-full flex-col");
/** Без vs-card-hover: его :hover гасил бы золотую кромку выбранной (как HOME_CARD_ON). */
const HERO_CARD_ON = vx(VS_CARD, "vs-card-on vs-sheen flex h-full w-full flex-col");

/**
 * «Посмотреть героя в сцене» (ТЗ Fara 22.12.2026). У выбранного героя — золотой контур:
 * это следующий шаг после выбора или загрузки фото. У остальных тихая, иначе лента из
 * двух десятков золотых кнопок спорила бы с главной кнопкой в доке.
 */
const SEE_BTN = vx(
  "mt-auto inline-flex min-h-11 w-full cursor-pointer items-center justify-center rounded-xl border border-vs-ink/12 bg-vs-ink/[0.05] px-1 py-1.5 text-center text-[12px] font-medium leading-[1.2] text-foreground/85 transition-colors hover:border-vs-accent/45 hover:text-foreground md:min-h-10",
  VS_FOCUS,
);

/** Кнопка «удалить» лежит на кадре: 28 px на вид, 44 px под пальцем. Видна всегда — в Telegram наводить нечем. */
const DELETE_BTN = vx(
  "absolute right-1.5 top-1.5 grid size-7 cursor-pointer place-items-center rounded-full bg-black/60 text-white transition-colors hover:bg-status-fail before:absolute before:-inset-2 before:content-['']",
  VS_FOCUS,
);

export type HeroCardProps = {
  character: StudioCharacter;
  selected: boolean;
  /** Герой уже стоит в сценах открытого мультфильма. */
  inMovie: boolean;
  onPick: (c: StudioCharacter) => void;
  /** Выбрать этого героя и открыть каталог сцен. */
  onSee: (c: StudioCharacter) => void;
  /** Только у своих героев: библиотечные общие, их не удалить. */
  onDelete?: () => void;
};

/**
 * Карточка героя: портрет с именем (выбрать героя) и под ними «Посмотреть героя в сцене».
 * Отметки поверх портрета чёрно-белые — они лежат на картинке в любой теме. «Удалить» —
 * соседняя кнопка, а не вложенная: кнопка внутри кнопки — невалидная разметка.
 */
export default function HeroCard({ character, selected, inMovie, onPick, onSee, onDelete }: HeroCardProps) {
  const { t } = useTranslation("common");
  const nameId = useId();
  const inMovieLabel = t("studio_ui.heroes_in_movie", { defaultValue: "В мультфильме" });
  const deleteLabel = t("studio_ui.hero_delete");
  return (
    <>
      <div className={vx(selected ? HERO_CARD_ON : HERO_CARD, CARD_BODY)}>
        <button
          type="button"
          data-hero-card=""
          data-hero-pick=""
          onClick={() => onPick(character)}
          aria-pressed={selected}
          title={character.name}
          className={vx("flex w-full cursor-pointer flex-col gap-1.5 rounded-xl text-left", VS_FOCUS)}
        >
          <span className="relative block aspect-square w-full overflow-hidden rounded-xl bg-surface-2">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              src={character.image}
              alt=""
              loading="lazy"
              decoding="async"
              draggable={false}
              className="h-full w-full object-cover"
            />
            {inMovie && (
              <span
                aria-hidden
                title={inMovieLabel}
                className="pointer-events-none absolute left-1 top-1 grid size-6 place-items-center rounded-full bg-black/65 text-[12px] text-white"
              >
                <FiFilm />
              </span>
            )}
            {selected && (
              <span
                aria-hidden
                className="pointer-events-none absolute bottom-1 right-1 grid size-6 place-items-center rounded-full bg-accent text-sm text-on-accent"
              >
                <FiCheck />
              </span>
            )}
          </span>
          <span
            id={nameId}
            className={vx(
              "block w-full truncate px-0.5 text-[12px] font-medium leading-4",
              selected ? "text-vs-accent" : "text-foreground/85",
            )}
          >
            {character.name}
          </span>
          {inMovie && <span className="sr-only">{inMovieLabel}</span>}
        </button>
        <button
          type="button"
          data-hero-see=""
          onClick={() => onSee(character)}
          // Подпись у всех карточек одна — читалке нужно имя героя.
          aria-describedby={nameId}
          className={vx(SEE_BTN, selected && VS_PILL_ON)}
        >
          {t("studio_ui.try_on")}
        </button>
      </div>
      {onDelete && (
        <button type="button" onClick={onDelete} title={deleteLabel} aria-label={deleteLabel} className={DELETE_BTN}>
          <FiX aria-hidden className="text-sm" />
        </button>
      )}
    </>
  );
}

export type HeroActionCardProps = {
  ref?: Ref<HTMLButtonElement>;
  icon: ReactNode;
  label: string;
  onClick: () => void;
  disabled?: boolean;
  busy?: boolean;
  /** Карточка раскрывает форму: открыта ли она и как её найти. */
  expanded?: boolean;
  controls?: string;
  /** Подсветить: человек пришёл из приветственного окна «Создать героя». */
  highlight?: boolean;
};

/**
 * Карточка-действие в начале ленты («Загрузить своего», «Нарисовать по
 * описанию»): с пунктирной кромкой — это не герой, а способ его завести. Две
 * такие стоят столбиком в высоту одного героя; значок занимает всё место над
 * подписью, сколько бы строк она ни заняла.
 */
export function HeroActionCard({ ref, icon, label, onClick, disabled, busy, expanded, controls, highlight }: HeroActionCardProps) {
  return (
    <button
      ref={ref}
      type="button"
      data-hero-card=""
      onClick={onClick}
      disabled={disabled}
      aria-busy={busy || undefined}
      aria-expanded={expanded}
      aria-controls={controls}
      title={label}
      className={vx(
        expanded || highlight ? HOME_CARD_ON : HOME_CARD,
        CARD_BODY,
        "!border-dashed disabled:cursor-not-allowed disabled:opacity-60",
        highlight && "ring-2 ring-vs-accent/60 ring-offset-2 ring-offset-background",
      )}
    >
      <span
        aria-hidden
        className="grid min-h-9 w-full flex-1 place-items-center rounded-xl bg-vs-ink/[0.04] text-2xl text-vs-accent"
      >
        {icon}
      </span>
      <span className="line-clamp-3 px-0.5 text-[12px] font-medium leading-tight text-foreground/85">{label}</span>
    </button>
  );
}

/**
 * Лента-заглушка, пока грузится витрина: карточки той же геометрии, что
 * настоящие. «Плёнка» переливается, только пока лента на экране.
 */
export function HeroStripSkeleton({ count }: { count: number }) {
  const [watch, seen] = useOnScreen<HTMLDivElement>();
  return (
    <div ref={watch} aria-hidden className={vx(CS_STRIP, "mt-4")}>
      <ul className={HERO_GRID}>
        {[0, 1].map((i) => (
          <li key={i} className={HERO_ACTION_ITEM}>
            <span className={vx(VS_CARD, "flex w-full flex-col", CARD_BODY)}>
              <span className={vx("block min-h-9 w-full flex-1 rounded-xl", seen ? "vs-film" : CS_SKELETON)} />
              <span className={vx("block h-3 w-3/4 rounded-full", CS_SKELETON)} />
            </span>
          </li>
        ))}
        {Array.from({ length: count }, (_, i) => (
          <li key={i} className={HERO_ITEM}>
            <span className={vx(VS_CARD, "flex w-full flex-col", CARD_BODY)}>
              <span className={vx("block aspect-square w-full rounded-xl", seen ? "vs-film" : CS_SKELETON)} />
              <span className={vx("block h-4 w-3/4 rounded-full", CS_SKELETON)} />
              <span className={vx("mt-auto block h-11 w-full rounded-xl md:h-10", CS_SKELETON)} />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
