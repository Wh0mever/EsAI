"use client";

import { useTranslation } from "react-i18next";
import { useEffect, useId, useRef, useState } from "react";
import type { KeyboardEvent, RefCallback } from "react";
import { FiLoader, FiPenTool, FiPlus, FiUpload, FiX } from "react-icons/fi";
import { deviceKeyHeader } from "@/tools/deviceKey";
import { fetchData } from "@/tools/fetchData";
import { trackFunnel } from "@/tools/funnel";
import { apiLang } from "@/lib/apiLang";
import { HERO_PROMPT_MAX, textLength } from "@/lib/studioDraft";
import type { EdgeFade } from "@/components/vstudio/home/strip/stripLogic";
import { EDGE_FADE } from "@/components/vstudio/home/strip/useEdgeFade";
import { VS_BTN_GOLD, VS_CARD, VS_ICON_BTN, VS_INPUT, vx } from "@/components/vstudio/ui/skin";
import { prefersReducedMotion } from "@/components/vstudio/ui/useAutoplayAllowed";
import type { ApiRefusal, AuthReason } from "./cartoonTypes";
import HeroCard, { HERO_ACTION_ITEM, HERO_GRID, HERO_ITEM, HeroActionCard } from "./library/HeroCard";
import { HERO_FILE_MAX, heroUploadRefusal } from "./library/heroUpload";
import { CS_ANCHOR, CS_STRIP } from "./ui/cartoonSkin";

export type StudioCharacter = {
  id: number;
  name: string;
  image: string;
  source: string;
  is_mine: boolean;
  category?: string;
  /** Для кого герой — берётся из его раздела; свои персонажи всегда видны. */
  audience?: "kids" | "adults";
};

export type CharacterPickerProps = {
  /** Вошёл ли человек: гость загружает своё фото, а нарисовать героя — только после входа. */
  authed?: boolean;
  /** Позвать окно входа вместо строчки с ошибкой под формой. */
  onNeedAuth?: (reason: AuthReason) => void;
  /** Не хватило кредитов на своего героя — показать окно оплаты.
   *  Раньше это была красная строка под формой, которой клиент не увидел. */
  onNeedCredits?: (required: number, balance: number) => void;
  /** Герои в порядке ленты (library/heroOrder). */
  characters: StudioCharacter[];
  value: StudioCharacter | null;
  /** Герои, уже стоящие в сценах открытого мультфильма, — с отметкой. */
  castIds?: ReadonlySet<number>;
  onPick: (c: StudioCharacter) => void;
  /** «Посмотреть героя в сцене» на карточке: выбрать героя и открыть каталог сцен. */
  onSee: (c: StudioCharacter) => void;
  onCreated: (c: StudioCharacter) => void;
  /** Свой герой удалён — убрать из списка. */
  onDeleted?: (id: number) => void;
  /** Цена «Создать героя» с сервера — та же, что спишется; null — кнопка без цены. */
  drawCredits?: number | null;
  balance: number | null;
  /** Прокручиваемый блок ленты и край, который гасить (useEdgeFade у секции: стрелки — в её шапке). */
  stripRef?: RefCallback<HTMLDivElement>;
  fade?: EdgeFade;
  /** id заголовка секции — подпись списка героев. */
  labelledBy?: string;
  /** Подсветить «Загрузить своего»: пришли из приветственного окна. */
  inviteUpload?: boolean;
};

const NO_CAST: ReadonlySet<number> = new Set();

/** С этой ширины форма «Нарисовать по описанию» помещается под лентой, не занимая экран. */
const WIDE_QUERY = "(min-width: 768px)";

/** Стрелки и Home/End переводят фокус по карточкам ленты: Tab по двум десяткам героев — долго.
 *  С кнопки «Посмотреть героя в сцене» — на такую же у соседнего героя. */
function moveFocus(e: KeyboardEvent<HTMLUListElement>) {
  const row = (e.target as HTMLElement).matches("[data-hero-see]") ? "[data-hero-see]" : "[data-hero-card]";
  const cards = [...e.currentTarget.querySelectorAll<HTMLElement>(row)];
  const at = cards.indexOf(e.target as HTMLElement);
  if (at < 0) return;
  const to =
    e.key === "ArrowRight" ? at + 1
    : e.key === "ArrowLeft" ? at - 1
    : e.key === "Home" ? 0
    : e.key === "End" ? cards.length - 1
    : -1;
  const next = cards[to];
  if (to < 0 || !next) return;
  e.preventDefault();
  next.focus();
}

/** Карточка героя за краем — подвозим к ней ленту. Страницу не двигаем. */
function bringCard(list: HTMLElement | null, hero: number | null) {
  const strip = list?.parentElement;
  const card = list?.querySelector<HTMLElement>(`[data-hero="${hero}"]`);
  if (!strip || !card) return;
  const edge = strip.getBoundingClientRect();
  const at = card.getBoundingClientRect();
  if (at.left >= edge.left && at.right <= edge.right) return;
  strip.scrollTo({ left: strip.scrollLeft + at.left - edge.left - (edge.width - at.width) / 2, behavior: "auto" });
}

/** Человек сейчас не у ленты героев: пишет в поле, открыл окно или ушёл к сценам. */
function busyElsewhere(list: HTMLElement | null): boolean {
  if (document.activeElement?.closest('[role="dialog"], textarea, select, input:not([type="file"])')) return true;
  const strip = list?.parentElement?.getBoundingClientRect();
  if (!strip) return true;
  const seen = Math.min(strip.bottom, window.innerHeight) - Math.max(strip.top, 0);
  return seen < strip.height / 3;
}

/**
 * CharacterPicker — первый шаг студии: кто будет героем мультфильма.
 *
 * Три пути, как просил клиент: взять готового, загрузить своего, нарисовать по
 * описанию. Это единственное место, где человек вообще что-то придумывает —
 * дальше он только выбирает готовые сцены.
 *
 * Персонаж важнее, чем кажется: именно его изображение потом переносится в
 * каждую сцену как референс и удерживает героя одинаковым. Поэтому лучше
 * работают карточки в полный рост на простом фоне — их и рисует генератор.
 *
 * Вид — лента карточек, как в видеостудии: в начале «Загрузить своего» и
 * «Нарисовать по описанию», за ними герои. Форма описания раскрывается под
 * лентой по нажатию — постоянно открытая, она занимала пол-экрана телефона.
 */
export default function CharacterPicker({
  authed = true,
  onNeedAuth,
  onNeedCredits,
  characters,
  value,
  castIds = NO_CAST,
  onPick,
  onSee,
  onCreated,
  onDeleted,
  drawCredits = null,
  balance,
  stripRef,
  fade = "none",
  labelledBy,
  inviteUpload = false,
}: CharacterPickerProps) {
  const { t, i18n } = useTranslation("common");
  const [prompt, setPrompt] = useState("");
  const [busy, setBusy] = useState<"upload" | "generate" | null>(null);
  const [error, setError] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);
  const listRef = useRef<HTMLUListElement | null>(null);
  const errorRef = useRef<HTMLParagraphElement | null>(null);
  // Только что добавленный герой: его карточку показываем, фокус — на её «Посмотреть героя в
  // сцене», это следующий шаг. Иначе карточка вставала за краем ленты (героев мультфильма
  // ставим раньше своих), а кнопка — под доком, и казалось, что фото не загрузилось.
  const [added, setAdded] = useState<number | null>(null);
  // Клиент: человек не находил, где писать описание. Поэтому вошедшему без своих
  // героев форма с 768 px открыта сразу (на телефоне она заняла бы пол-экрана).
  // Лента героев монтирует нас уже после загрузки — список героев известен.
  const [drawOpen, setDrawOpen] = useState(
    () => authed && !characters.some((c) => c.is_mine) && typeof window !== "undefined" && window.matchMedia?.(WIDE_QUERY).matches === true,
  );
  // Открыли нажатием — фокус в поле; открытую с порога не трогаем: курсор в поле
  // увёл бы с начала страницы и на телефоне поднял бы клавиатуру.
  const [drawFocus, setDrawFocus] = useState(false);
  const drawRef = useRef<HTMLButtonElement | null>(null);
  const areaRef = useRef<HTMLTextAreaElement | null>(null);
  const formId = useId();
  const titleId = useId();
  const noteId = useId();

  // Форму открыли — сразу в поле: за этим её и открывали.
  useEffect(() => {
    if (drawOpen && drawFocus) areaRef.current?.focus();
  }, [drawOpen, drawFocus]);

  useEffect(() => {
    if (added === null) return;
    // Пока фото грузилось, человек занялся другим: ни страницу, ни курсор у него не отнимаем.
    if (busyElsewhere(listRef.current)) {
      bringCard(listRef.current, added);
      return;
    }
    const card = listRef.current?.querySelector<HTMLElement>(`[data-hero="${added}"]`);
    card?.scrollIntoView({
      behavior: prefersReducedMotion() ? "auto" : "smooth",
      block: "nearest",
      inline: "center",
    });
    card?.querySelector<HTMLElement>("[data-hero-see]")?.focus({ preventScroll: true });
  }, [added]);

  // Вернулись после входа к своему герою, а его карточка за краем: в ленте раньше неё стоят герои
  // начатого мультфильма. Подвозим ленту к нему — человек должен увидеть, что герой на месте.
  // Страницу не двигаем: её везёт студия.
  const openedWith = useRef(value?.is_mine ? value.id : null);
  useEffect(() => bringCard(listRef.current, openedWith.current), []);

  // Причина отказа встаёт под лентой, а на невысоком телефоне там уже док: человек выбрал файл,
  // и будто ничего не произошло. Показываем строку.
  useEffect(() => {
    if (error) errorRef.current?.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
  }, [error]);

  // Ключ браузера — только гостю: по нему сервер отличает его от вошедшего с истёкшей сессией
  // (тому отвечает 401, и fetchData обновит вход и повторит запрос сам).
  const guestKey = () => (authed ? undefined : deviceKeyHeader());

  /** Свернуть форму и вернуть фокус на карточку, которая её открыла. */
  const closeDraw = () => {
    setDrawOpen(false);
    drawRef.current?.focus();
  };

  /** Удалить своего героя. Клиент: «надо, чтоб своего героя можно было удалить». */
  const remove = async (c: StudioCharacter) => {
    if (!confirm(t("studio_ui.hero_delete_confirm", { name: c.name }))) return;
    setError("");
    // true, а не authed: вошли в соседней вкладке — герой уже в аккаунте, а эта страница ещё гостевая.
    const res = await fetchData(`cartoon/characters/${c.id}/`, "DELETE", null, true, guestKey());
    if (res.ok) onDeleted?.(c.id);
    else setError((res.data as ApiRefusal)?.detail || t("studio_ui.err_upload"));
  };

  /** Своё фото — герой. Гостю тоже можно (ТЗ Fara 22.12.2026): сервер запомнит героя за
   *  браузером, а после входа перепишет на аккаунт — загружать снова не придётся. */
  const upload = async (file: File) => {
    setError("");
    if (file.size > HERO_FILE_MAX) {
      setError(t("studio_ui.err_photo_big"));
      return;
    }
    setBusy("upload");
    const fd = new FormData();
    fd.append("image", file);
    fd.append("name", file.name.replace(/\.[^.]+$/, "").slice(0, 60) || t("studio_ui.my_character"));
    const res = await fetchData<StudioCharacter>(
      `cartoon/characters/?lang=${apiLang(i18n.language)}`, "POST", fd, authed, guestKey()
    );
    setBusy(null);
    if (res.ok && res.data) {
      onCreated(res.data);
      onPick(res.data);
      setAdded(res.data.id);
      trackFunnel("studio_hero_upload", { authed });
      return;
    }
    const refused = heroUploadRefusal(i18n.language, res.status, res.data);
    if ("auth" in refused) onNeedAuth?.(refused.auth);
    else setError(refused.text ?? t(refused.error));
  };

  const generate = async () => {
    if (!authed) {
      onNeedAuth?.("draw");
      return;
    }
    const p = prompt.trim();
    if (!p) {
      setError(t("studio_ui.err_describe"));
      return;
    }
    if (textLength(p) > HERO_PROMPT_MAX) {
      setError(t("studio_ui.draw_too_long", { max: HERO_PROMPT_MAX }));
      return;
    }
    setBusy("generate");
    setError("");
    const res = await fetchData<StudioCharacter>(
      "cartoon/characters/generate/", "POST", { prompt: p }, true
    );
    setBusy(null);
    if (res.ok && res.data) {
      onCreated(res.data);
      onPick(res.data);
      setAdded(res.data.id);
      setPrompt("");
      // Герой готов и уже выбран — форма своё отработала.
      closeDraw();
    } else {
      const d = res.data as ApiRefusal;
      if (d?.required) {
        onNeedCredits?.(Number(d.required), Number(d.balance ?? 0));
      } else {
        setError(d?.detail || t("studio_ui.err_draw"));
      }
    }
  };

  const uploadLabel = t("studio_ui.heroes_upload", { defaultValue: "Загрузить своего" });
  const drawLabel = t("studio_ui.heroes_draw", { defaultValue: "Нарисовать по описанию" });

  return (
    <>
      {/* Поля по вертикали — чтобы лента не срезала кольцо фокуса карточек. */}
      <div
        ref={stripRef}
        data-hero-strip=""
        className={vx(CS_STRIP, EDGE_FADE[fade], "mt-4 snap-x snap-proximity scroll-px-4 sm:scroll-px-6")}
      >
        <ul ref={listRef} aria-labelledby={labelledBy} onKeyDown={moveFocus} className={HERO_GRID}>
          <li className={HERO_ACTION_ITEM} data-hero-upload="">
            <HeroActionCard
              icon={
                busy === "upload" ? <FiLoader className="animate-spin motion-reduce:animate-none" /> : <FiUpload />
              }
              label={uploadLabel}
              busy={busy === "upload"}
              disabled={busy !== null}
              highlight={inviteUpload}
              onClick={() => fileRef.current?.click()}
            />
          </li>
          <li className={HERO_ACTION_ITEM}>
            <HeroActionCard
              ref={drawRef}
              icon={<FiPenTool />}
              label={drawLabel}
              expanded={drawOpen}
              controls={drawOpen ? formId : undefined}
              onClick={() => {
                // Рисование стоит кредитов — окно входа сразу, а не строчкой под
                // формой, которой не видно (жалоба клиента).
                if (!authed) {
                  onNeedAuth?.("draw");
                  return;
                }
                setDrawFocus(true);
                setDrawOpen((v) => !v);
              }}
            />
          </li>
          {characters.map((c) => (
            <li key={c.id} data-hero={c.id} className={vx(HERO_ITEM, CS_ANCHOR)}>
              <HeroCard
                character={c}
                selected={value?.id === c.id}
                inMovie={castIds.has(c.id)}
                onPick={onPick}
                onSee={onSee}
                // Своего героя можно убрать. Библиотечных — нет: они общие.
                onDelete={c.is_mine ? () => void remove(c) : undefined}
              />
            </li>
          ))}
        </ul>
      </div>
      <input
        ref={fileRef}
        type="file"
        accept="image/*"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) void upload(f);
          e.target.value = "";
        }}
      />

      {/* Клиент: человек не понимал, куда вводить описание — поле выглядело
          как строка-пример. Поэтому схема простая и одинаковая во всей студии:
          заголовок → короткая подсказка → большое поле → кнопка. */}
      {drawOpen && (
        <div id={formId} className={vx(VS_CARD, "mt-3 max-w-xl p-4")}>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h3 id={titleId} className="text-sm font-semibold text-foreground">
                {drawLabel}
              </h3>
              <p id={noteId} className="mt-1 text-[13px] leading-snug text-muted">
                {t("studio_ui.draw_note")}
              </p>
            </div>
            <button
              type="button"
              onClick={closeDraw}
              aria-label={t("studio_ui.collapse")}
              title={t("studio_ui.collapse")}
              className={vx(VS_ICON_BTN, "-mr-1 -mt-1")}
            >
              <FiX aria-hidden />
            </button>
          </div>
          <textarea
            ref={areaRef}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                e.preventDefault();
                closeDraw();
                return;
              }
              if (e.key === "Enter" && !e.shiftKey && !busy) {
                e.preventDefault();
                void generate();
              }
            }}
            rows={2}
            placeholder={t("studio_ui.draw_placeholder")}
            aria-labelledby={titleId}
            aria-describedby={noteId}
            // !min-h: у VS_INPUT с 768 px своя min-h-10, и поле сжималось до двух строк.
            className={vx(VS_INPUT, "mt-3 !min-h-[76px] resize-none py-2.5 leading-snug max-sm:text-base")}
          />
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2">
            <span
              className={vx(
                "text-xs tabular-nums",
                textLength(prompt.trim()) > HERO_PROMPT_MAX ? "text-status-fail" : "text-muted-2",
              )}
              aria-label={t("studio_ui.custom_counter_label", { n: textLength(prompt.trim()), max: HERO_PROMPT_MAX })}
            >
              {textLength(prompt.trim())} / {HERO_PROMPT_MAX}
            </span>
            {balance !== null && (
              <p className="text-xs text-muted-2">{t("studio_ui.balance", { count: balance })}</p>
            )}
            <button
              type="button"
              onClick={() => void generate()}
              disabled={busy !== null}
              aria-busy={busy === "generate" || undefined}
              className={vx(VS_BTN_GOLD, "w-full sm:ml-auto sm:w-auto")}
            >
              {busy === "generate" ? (
                <FiLoader aria-hidden className="animate-spin motion-reduce:animate-none" />
              ) : (
                <FiPlus aria-hidden />
              )}
              {/* Цена — до нажатия, как у примерки и съёмки. */}
              {busy === "generate"
                ? t("studio_ui.drawing")
                : drawCredits !== null
                  ? t("studio_ui.draw_btn_price", { credits: drawCredits })
                  : t("studio_ui.draw_btn")}
            </button>
          </div>
        </div>
      )}

      {error && (
        <p ref={errorRef} role="alert" className={vx("mt-3 text-sm text-status-fail", CS_ANCHOR)}>
          {error}
        </p>
      )}
    </>
  );
}
