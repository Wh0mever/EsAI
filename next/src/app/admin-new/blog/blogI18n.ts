// Переводы статей блога в админке (Fara 09.12.2026): подписи состояний и какие
// поля перевода отправить при сохранении. Чистый модуль — его проверяет blogI18n.test.mjs.

export type I18nLang = "en" | "kg";
export const I18N_LANGS: readonly I18nLang[] = ["en", "kg"];

export type I18nState = "ok" | "stale" | "missing" | "copy" | "stub" | "partial" | "wrong";

export const LANG_TITLE: Record<I18nLang, string> = { en: "Английский", kg: "Кыргызский" };

export type StateInfo = { label: string; hint: string; tone: "ok" | "warn" | "bad" };

const STATES: Record<I18nState, StateInfo> = {
  ok: { label: "Переведено", hint: "На сайте статья показывается на этом языке.", tone: "ok" },
  stale: {
    label: "Устарел",
    hint: "Русский текст правили после перевода — перевод обновится сам; на сайте пока прежний.",
    tone: "warn",
  },
  missing: { label: "Нет перевода", hint: "На сайте вместо перевода показывается русский текст.", tone: "bad" },
  copy: { label: "Копия русского", hint: "Вместо перевода лежит русский текст — на сайте показывается русский.", tone: "bad" },
  stub: {
    label: "Заглушка",
    hint: "Вместо перевода — «статья пока на русском»; на сайте показывается русский текст.",
    tone: "bad",
  },
  partial: {
    label: "Обрывок",
    hint: "Перевод намного короче русского — оборван; на сайте показывается русский текст.",
    tone: "bad",
  },
  wrong: {
    label: "Не тот язык",
    hint: "В поле перевода текст на другом языке (например, английский вместо кыргызского) — на сайте показывается русский текст.",
    tone: "bad",
  },
};

export function stateInfo(state: string | undefined | null): StateInfo {
  return STATES[(state || "missing") as I18nState] || STATES.missing;
}

/** Нужен ли перевод (кнопка «Перевести», а не «Перевести заново»). */
export function needsTranslation(state: string | undefined | null): boolean {
  return state !== "ok";
}

export type LangFields = { title: string; excerpt: string; content: string };
export type LangForm = Record<I18nLang, LangFields>;

export function emptyLangForm(): LangForm {
  return { en: { title: "", excerpt: "", content: "" }, kg: { title: "", excerpt: "", content: "" } };
}

/** Поля перевода из ответа GET manage/blog/<id>/. */
export function langFormFrom(post: Record<string, unknown> | null | undefined): LangForm {
  const form = emptyLangForm();
  for (const lang of I18N_LANGS) {
    for (const kind of ["title", "excerpt", "content"] as const) {
      const value = post?.[`${kind}_${lang}`];
      form[lang][kind] = typeof value === "string" ? value : "";
    }
  }
  return form;
}

/**
 * Поля перевода, которые админ изменил: только их и отправляем. Иначе сохранение
 * русского текста затирало бы перевод, пришедший, пока страница была открыта.
 */
export function changedLangFields(form: LangForm, orig: LangForm): Record<string, string> {
  const out: Record<string, string> = {};
  for (const lang of I18N_LANGS) {
    for (const kind of ["title", "excerpt", "content"] as const) {
      if (form[lang][kind] !== orig[lang][kind]) out[`${kind}_${lang}`] = form[lang][kind];
    }
  }
  return out;
}

/** Есть ли несохранённые правки перевода на языке lang. */
export function langDirty(form: LangForm, orig: LangForm, lang: I18nLang): boolean {
  return (["title", "excerpt", "content"] as const).some((kind) => form[lang][kind] !== orig[lang][kind]);
}

/**
 * Новое состояние с сервера поверх формы — по полям: поле, которое админ не трогал,
 * берётся с сервера, несохранённая правка остаётся. Раньше язык с правкой сохранялся
 * целиком, и его нетронутые поля после свежего перевода выглядели изменёнными:
 * «Сохранить» затирал перевод старым текстом и навсегда помечал язык ручным.
 */
export function mergeLangForm(form: LangForm, orig: LangForm, fresh: LangForm): LangForm {
  const next = emptyLangForm();
  for (const lang of I18N_LANGS) {
    for (const kind of ["title", "excerpt", "content"] as const) {
      next[lang][kind] = form[lang][kind] !== orig[lang][kind] ? form[lang][kind] : fresh[lang][kind];
    }
  }
  return next;
}

/** «10.12.2026, 14:05» из ISO-времени перевода. */
export function fmtWhen(iso: string | undefined | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
}
