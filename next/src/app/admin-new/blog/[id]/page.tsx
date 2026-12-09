"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { fetchData } from "@/tools/fetchData";
import { FiExternalLink, FiGlobe, FiRefreshCw, FiTrash2 } from "react-icons/fi";
import {
  I18N_LANGS,
  LANG_TITLE,
  changedLangFields,
  emptyLangForm,
  fmtWhen,
  langDirty,
  langFormFrom,
  mergeLangForm,
  needsTranslation,
  stateInfo,
  type I18nLang,
  type LangForm,
} from "../blogI18n";

type TranslationMeta = {
  src?: string;
  at?: string;
  model?: string;
  auto?: boolean;
  title_manual?: boolean;
  excerpt_manual?: boolean;
};

type BlogPost = {
  id: number;
  slug: string;
  title_ru: string;
  title_en: string;
  title_kg: string;
  content_ru: string;
  content_en: string;
  content_kg: string;
  excerpt: string;
  excerpt_en?: string;
  excerpt_kg?: string;
  meta_title: string;
  meta_description: string;
  author: string;
  is_published: boolean;
  published_at: string | null;
  // Переводы (Fara 09.12.2026)
  translations?: {
    en?: TranslationMeta;
    kg?: TranslationMeta;
    errors?: Partial<Record<I18nLang, { at?: string; why?: string }>>;
  };
  i18n_state?: Partial<Record<I18nLang, string>>;
  i18n_outdated?: Partial<Record<I18nLang, boolean>>;
  translating?: boolean;
};

const INPUT =
  "rounded-lg bg-surface-2 border border-border px-3 py-2 text-sm text-foreground focus:border-accent outline-none";

const TONE: Record<"ok" | "warn" | "bad", string> = {
  ok: "bg-emerald-400/10 text-emerald-400",
  warn: "bg-amber-400/10 text-amber-400",
  bad: "bg-rose-400/10 text-rose-400",
};

// Перевод идёт 1–3 минуты: первые две минуты спрашиваем часто, потом реже. Через
// 16 минут сами больше не спрашиваем (статья может ждать очереди до получаса) —
// показываем «Проверить сейчас» и открываем кнопки и поля.
const POLL_FAST_MS = 4000;
const POLL_SLOW_MS = 15000;
const POLL_FAST_FOR_MS = 2 * 60 * 1000;
const POLL_GIVE_UP_MS = 16 * 60 * 1000;

export default function AdminBlogEditPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const id = params?.id ?? "new";
  const isNew = id === "new";

  const [loading, setLoading] = useState(!isNew);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const [titleRu, setTitleRu] = useState("");
  const [slug, setSlug] = useState("");
  const [contentRu, setContentRu] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [metaTitle, setMetaTitle] = useState("");
  const [metaDescription, setMetaDescription] = useState("");
  const [isPublished, setIsPublished] = useState(false);

  // Переводы: последнее состояние с сервера, форма ручной правки и её исходник.
  const [server, setServer] = useState<BlogPost | null>(null);
  // form — что в полях, orig — что пришло с сервера: разница и есть ручная правка.
  const [langs, setLangs] = useState<{ form: LangForm; orig: LangForm }>(() => ({
    form: emptyLangForm(),
    orig: emptyLangForm(),
  }));
  const langForm = langs.form;
  const langOrig = langs.orig;
  const [i18nBusy, setI18nBusy] = useState<I18nLang | null>(null);
  const [i18nMsg, setI18nMsg] = useState<string | null>(null);
  const pollStarted = useRef<number | null>(null);
  // Ждали дольше POLL_GIVE_UP_MS, а статья всё ещё «переводится».
  const [stalled, setStalled] = useState(false);

  /** Новое состояние с сервера: несохранённые правки перевода не трогаем. */
  const applyServer = useCallback((p: BlogPost) => {
    setServer(p);
    const fresh = langFormFrom(p);
    setLangs(({ form, orig }) => ({ form: mergeLangForm(form, orig, fresh), orig: fresh }));
  }, []);

  useEffect(() => {
    if (isNew) return;
    let alive = true;
    (async () => {
      const res = await fetchData<BlogPost>(`manage/blog/${id}/`, "GET", null, true);
      if (!alive) return;
      if (res.ok && res.data) {
        const p = res.data;
        setTitleRu(p.title_ru || "");
        setSlug(p.slug || "");
        setContentRu(p.content_ru || "");
        setExcerpt(p.excerpt || "");
        setMetaTitle(p.meta_title || "");
        setMetaDescription(p.meta_description || "");
        setIsPublished(Boolean(p.is_published));
        const fresh = langFormFrom(p);
        setLangs({ form: fresh, orig: fresh });
        setServer(p);
      } else {
        setError(res.error || "Статья не найдена");
      }
      setLoading(false);
    })();
    return () => {
      alive = false;
    };
  }, [id, isNew]);

  // Пока статья переводится — обновляем состояние, чтобы перевод появился сам.
  const translating = Boolean(server?.translating);
  // Кнопки и поля перевода закрыты, пока идёт перевод, — но не дольше POLL_GIVE_UP_MS.
  const locked = translating && !stalled;
  useEffect(() => {
    if (isNew || !translating) {
      pollStarted.current = null;
      return;
    }
    if (stalled) return;
    if (pollStarted.current === null) pollStarted.current = Date.now();
    const elapsed = Date.now() - pollStarted.current;
    const timer = window.setTimeout(async () => {
      const res = await fetchData<BlogPost>(`manage/blog/${id}/`, "GET", null, true);
      if (res.ok && res.data) {
        applyServer(res.data);
        // Последняя проверка после 16 минут: всё ещё «переводится» — больше не спрашиваем сами.
        if (res.data.translating && elapsed > POLL_GIVE_UP_MS) setStalled(true);
      } else {
        setServer((s) => (s ? { ...s } : s)); // сеть мигнула — следующая попытка по таймеру
      }
    }, elapsed < POLL_FAST_FOR_MS ? POLL_FAST_MS : POLL_SLOW_MS);
    return () => window.clearTimeout(timer);
  }, [isNew, translating, stalled, server, id, applyServer]);

  /** «Проверить сейчас»: свежее состояние и снова автообновление. */
  const recheck = async () => {
    const res = await fetchData<BlogPost>(`manage/blog/${id}/`, "GET", null, true);
    if (res.ok && res.data) applyServer(res.data);
    pollStarted.current = null;
    setStalled(false);
  };

  const translate = async (lang: I18nLang, force: boolean) => {
    if (isNew || i18nBusy) return;
    if (langDirty(langForm, langOrig, lang)) {
      setI18nMsg(`Сначала сохраните или отмените ручные правки: ${LANG_TITLE[lang].toLowerCase()} перевод изменён.`);
      return;
    }
    setI18nBusy(lang);
    setI18nMsg(null);
    const res = await fetchData<{ queued: string[]; detail?: string }>(
      `manage/blog/${id}/translate/`, "POST", { force, langs: [lang] }, true
    );
    if (!res.ok) {
      setI18nBusy(null);
      setI18nMsg(res.error || "Не удалось запустить перевод");
      return;
    }
    setI18nMsg(res.data?.detail || null);
    const fresh = await fetchData<BlogPost>(`manage/blog/${id}/`, "GET", null, true);
    if (fresh.ok && fresh.data) applyServer(fresh.data);
    pollStarted.current = null;
    setStalled(false);
    // Кнопки открываются, когда на экране уже «Переводится…»: раньше второй клик (EN,
    // сразу за ним KG) успевал до того, как страница узнавала о первом переводе.
    setI18nBusy(null);
  };

  const setLangField = (lang: I18nLang, kind: "title" | "excerpt" | "content", value: string) =>
    setLangs((s) => ({ ...s, form: { ...s.form, [lang]: { ...s.form[lang], [kind]: value } } }));

  const save = async () => {
    if (!titleRu.trim() || !slug.trim()) {
      setSaveError("Заполните заголовок и URL статьи");
      return;
    }
    setSaving(true);
    setSaveError(null);
    const payload = {
      slug: slug.trim(),
      title_ru: titleRu.trim(),
      content_ru: contentRu,
      excerpt,
      meta_title: metaTitle,
      meta_description: metaDescription,
      is_published: isPublished,
      // Только то, что поправили руками: иначе сохранение затёрло бы свежий автоперевод.
      ...(isNew ? {} : changedLangFields(langForm, langOrig)),
    };
    const res = isNew
      ? await fetchData<BlogPost>("manage/blog/", "POST", payload, true)
      : await fetchData<BlogPost>(`manage/blog/${id}/`, "PATCH", payload, true);
    setSaving(false);
    if (res.ok) {
      router.push("/admin-new/blog");
    } else {
      setSaveError(res.error || "Не удалось сохранить статью");
    }
  };

  const remove = async () => {
    if (isNew) return;
    if (!window.confirm("Удалить статью безвозвратно?")) return;
    setDeleting(true);
    const res = await fetchData(`manage/blog/${id}/`, "DELETE", null, true);
    setDeleting(false);
    if (res.ok) {
      router.push("/admin-new/blog");
    } else {
      setSaveError(res.error || "Не удалось удалить статью");
    }
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-64 animate-pulse rounded-lg bg-surface-2" />
        <div className="h-96 animate-pulse rounded-2xl bg-surface-2" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-2xl border border-border bg-surface p-6 text-sm text-muted">
        {error}{" "}
        <Link href="/admin-new/blog" className="text-accent hover:underline">
          ← К списку статей
        </Link>
      </div>
    );
  }

  return (
    <div className="max-w-3xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">
          {isNew ? "Новая статья" : "Редактирование статьи"}
        </h1>
        {!isNew && isPublished && slug && (
          <a
            href={`/blog/${slug}`}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1.5 text-sm text-accent hover:underline"
          >
            <FiExternalLink className="h-4 w-4" />
            Открыть на сайте
          </a>
        )}
      </div>

      <div className="space-y-4 rounded-2xl border border-border bg-surface p-5 md:p-6">
        <label className="block">
          <span className="mb-1 block text-sm text-muted">Заголовок</span>
          <input
            type="text"
            className={`${INPUT} w-full`}
            value={titleRu}
            onChange={(e) => setTitleRu(e.target.value)}
            placeholder="Например: Как выбрать AI-модель для работы"
          />
        </label>

        <label className="block">
          <span className="mb-1 block text-sm text-muted">
            URL (латиницей, через дефис)
          </span>
          <div className="flex items-center gap-2">
            <span className="text-sm text-muted-2">/blog/</span>
            <input
              type="text"
              className={`${INPUT} w-full font-mono`}
              value={slug}
              onChange={(e) => setSlug(e.target.value)}
              placeholder="kak-vybrat-ai-model"
            />
          </div>
        </label>

        <label className="block">
          <span className="mb-1 block text-sm text-muted">Текст статьи</span>
          <textarea
            rows={20}
            className={`${INPUT} w-full font-mono leading-relaxed`}
            value={contentRu}
            onChange={(e) => setContentRu(e.target.value)}
            placeholder={"## Заголовок раздела\n\nОбычный текст…"}
          />
          <span className="mt-1 block text-xs text-muted-2">
            Markdown: ## заголовки, **жирный**, списки „- &quot;
          </span>
        </label>

        <label className="block">
          <span className="mb-1 block text-sm text-muted">
            Краткое описание (анонс в списке статей)
          </span>
          <textarea
            rows={3}
            className={`${INPUT} w-full`}
            value={excerpt}
            onChange={(e) => setExcerpt(e.target.value)}
          />
        </label>

        <details className="rounded-xl border border-border bg-surface-2/50 p-4">
          <summary className="cursor-pointer text-sm font-medium text-muted">
            SEO-настройки (необязательно)
          </summary>
          <div className="mt-4 space-y-4">
            <label className="block">
              <span className="mb-1 block text-sm text-muted">SEO title</span>
              <input
                type="text"
                className={`${INPUT} w-full`}
                value={metaTitle}
                onChange={(e) => setMetaTitle(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-sm text-muted">SEO description</span>
              <textarea
                rows={2}
                className={`${INPUT} w-full`}
                value={metaDescription}
                onChange={(e) => setMetaDescription(e.target.value)}
              />
            </label>
          </div>
        </details>

        <label className="inline-flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            className="h-4 w-4 accent-accent"
            checked={isPublished}
            onChange={(e) => setIsPublished(e.target.checked)}
          />
          Опубликована (видна на сайте)
        </label>
      </div>

      {isNew ? (
        <p className="text-sm text-muted">
          <FiGlobe className="mr-1 inline h-4 w-4 align-[-2px]" />
          Английский и кыргызский переводы сделаются сами после публикации статьи.
        </p>
      ) : (
        <section
          aria-labelledby="blog-i18n-title"
          className="space-y-4 rounded-2xl border border-border bg-surface p-5 md:p-6"
        >
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 id="blog-i18n-title" className="flex items-center gap-2 text-base font-semibold">
                <FiGlobe className="h-4 w-4 text-muted" />
                Переводы
              </h2>
              <p className="mt-1 text-xs text-muted-2">
                Опубликованная статья переводится на английский и кыргызский сама — после публикации
                и после правки русского текста. Перевод занимает 1–3 минуты, на сайте он появляется
                в течение 5 минут после готовности (сайт обновляет статьи раз в 5 минут).
              </p>
            </div>
            {locked && (
              <span role="status" className="inline-flex items-center gap-1.5 rounded-full bg-accent/10 px-3 py-1 text-xs font-medium text-accent">
                <FiRefreshCw className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none" />
                Переводится…
              </span>
            )}
            {translating && stalled && (
              <span role="status" className="inline-flex flex-wrap items-center gap-x-2 gap-y-1 rounded-xl bg-amber-400/10 px-3 py-1.5 text-xs font-medium text-amber-400">
                Перевод идёт дольше обычного — страница больше не обновляется сама.
                <button
                  type="button"
                  onClick={recheck}
                  className="underline underline-offset-2 hover:no-underline"
                >
                  Проверить сейчас
                </button>
              </span>
            )}
          </div>

          <ul className="divide-y divide-border rounded-xl border border-border">
            {I18N_LANGS.map((lang) => {
              const state = server?.i18n_state?.[lang];
              const info = stateInfo(state);
              const meta = server?.translations?.[lang];
              const err = server?.translations?.errors?.[lang];
              const outdated = Boolean(server?.i18n_outdated?.[lang]) && meta?.auto === false;
              const canOpen = isPublished && slug && (state === "ok" || state === "stale");
              const busy = i18nBusy === lang;
              return (
                <li key={lang} className="flex flex-col gap-2 p-4 sm:flex-row sm:items-start sm:justify-between">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">{LANG_TITLE[lang]}</span>
                      <span className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${TONE[info.tone]}`}>
                        {info.label}
                      </span>
                      {meta?.auto === false && (
                        <span className="rounded-full bg-surface-2 px-2.5 py-0.5 text-xs text-muted">правлен вручную</span>
                      )}
                    </div>
                    <p className="text-xs text-muted-2">{info.hint}</p>
                    {meta?.at && (
                      <p className="text-xs text-muted-2">
                        {meta.auto === false ? "Правка" : "Перевод"}: {fmtWhen(meta.at)}
                        {meta.model ? ` · ${meta.model}` : ""}
                      </p>
                    )}
                    {outdated && (
                      <p className="text-xs text-amber-400">
                        Русский текст меняли после ручной правки — проверьте перевод или нажмите «Перевести заново».
                      </p>
                    )}
                    {err?.why && (
                      <p className="text-xs text-rose-400">
                        Последняя попытка {err.at ? `(${fmtWhen(err.at)}) ` : ""}не удалась: {err.why}
                      </p>
                    )}
                  </div>
                  <div className="flex shrink-0 flex-wrap items-center gap-2">
                    {canOpen && (
                      <a
                        href={`/blog/${slug}?lang=${lang}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs text-accent hover:underline"
                      >
                        <FiExternalLink className="h-3.5 w-3.5" />
                        На сайте
                      </a>
                    )}
                    <button
                      type="button"
                      onClick={() => translate(lang, !needsTranslation(state))}
                      disabled={i18nBusy !== null || locked}
                      className="rounded-lg border border-border px-3 py-1.5 text-xs font-medium transition-colors hover:border-accent hover:text-accent disabled:opacity-50"
                    >
                      {busy ? "Запуск…" : needsTranslation(state) ? "Перевести" : "Перевести заново"}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>

          {i18nMsg && <p className="text-sm text-muted" role="status">{i18nMsg}</p>}

          {I18N_LANGS.map((lang) => (
            <details key={lang} className="rounded-xl border border-border bg-surface-2/50 p-4">
              <summary className="cursor-pointer text-sm font-medium text-muted">
                {LANG_TITLE[lang]} перевод — поправить вручную
                {langDirty(langForm, langOrig, lang) && <span className="ml-2 text-xs text-amber-400">есть несохранённые правки</span>}
              </summary>
              <fieldset disabled={locked} className="mt-4 space-y-4 disabled:opacity-60">
                <p className="text-xs text-muted-2">
                  Поправленный вручную текст машина больше сама не перезаписывает — только по кнопке
                  «Перевести заново». Очистите текст и сохраните, чтобы его перевела машина.
                </p>
                <label className="block">
                  <span className="mb-1 block text-sm text-muted">Заголовок</span>
                  <input
                    type="text"
                    className={`${INPUT} w-full`}
                    value={langForm[lang].title}
                    onChange={(e) => setLangField(lang, "title", e.target.value)}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-sm text-muted">Анонс</span>
                  <textarea
                    rows={3}
                    className={`${INPUT} w-full`}
                    value={langForm[lang].excerpt}
                    onChange={(e) => setLangField(lang, "excerpt", e.target.value)}
                  />
                </label>
                <label className="block">
                  <span className="mb-1 block text-sm text-muted">Текст</span>
                  <textarea
                    rows={14}
                    className={`${INPUT} w-full font-mono leading-relaxed`}
                    value={langForm[lang].content}
                    onChange={(e) => setLangField(lang, "content", e.target.value)}
                  />
                </label>
                {langDirty(langForm, langOrig, lang) && (
                  <button
                    type="button"
                    onClick={() => setLangs((s) => ({ ...s, form: { ...s.form, [lang]: s.orig[lang] } }))}
                    className="text-xs text-muted underline underline-offset-2 hover:text-foreground"
                  >
                    Отменить правки перевода
                  </button>
                )}
              </fieldset>
            </details>
          ))}
        </section>
      )}

      {saveError && <p className="text-sm text-rose-400">{saveError}</p>}

      <div className="flex flex-wrap items-center gap-3">
        <button
          onClick={save}
          disabled={saving}
          className="rounded-xl bg-accent px-6 py-2.5 text-sm font-semibold text-on-accent transition-opacity hover:opacity-90 disabled:opacity-50"
        >
          {saving ? "Сохранение…" : "Сохранить"}
        </button>
        <Link
          href="/admin-new/blog"
          className="rounded-xl border border-border px-5 py-2.5 text-sm text-muted transition-colors hover:text-foreground"
        >
          Отмена
        </Link>
        {!isNew && (
          <button
            onClick={remove}
            disabled={deleting}
            className="ml-auto inline-flex items-center gap-1.5 rounded-xl border border-rose-400/30 px-4 py-2.5 text-sm text-rose-400 transition-colors hover:bg-rose-400/10 disabled:opacity-50"
          >
            <FiTrash2 className="h-4 w-4" />
            {deleting ? "Удаление…" : "Удалить"}
          </button>
        )}
      </div>
    </div>
  );
}
