// Язык статьи блога: какой текст показать посетителю и подписи страниц /blog.
//
// Fara 09.12.2026: «статьи блога не переводит ни на английский, ни на кыргызский».
// Сайт рисовал блог только по-русски. Теперь статья показывается на языке
// посетителя, если у неё есть настоящий перевод (API отдаёт translated.en/kg —
// заглушки «статья пока на русском» и копии русского текста переводом не считаются),
// иначе — русская версия с пометкой.
//
// Чистый модуль без next/* и "@/": его проверяют node-тесты (lang.test.mjs).

export type BlogLang = "ru" | "en" | "kg";
export const BLOG_LANGS: readonly BlogLang[] = ["ru", "en", "kg"];

/** Код языка для hreflang и атрибута lang: у кыргызского это ky. */
export function htmlLang(lang: BlogLang): string {
  return lang === "kg" ? "ky" : lang;
}

/** ru / en / kg (и ky) из параметра адреса или cookie; остальное — null. */
export function parseBlogLang(value: unknown): BlogLang | null {
  const raw = Array.isArray(value) ? value[0] : value;
  const v = String(raw ?? "").trim().toLowerCase();
  if (v === "ky") return "kg";
  return (BLOG_LANGS as readonly string[]).includes(v) ? (v as BlogLang) : null;
}

/**
 * Язык интерфейса — то же правило, что в корневом app/layout.tsx: ручной выбор
 * (NEXT_LOCALE_MANUAL=1 + NEXT_LOCALE) залипает, иначе язык браузера.
 * Явный ?lang= в адресе статьи важнее всего (ссылки переключателя, hreflang).
 */
export function pickBlogLang(input: {
  query?: unknown;
  manual?: boolean;
  cookieLang?: unknown;
  browserLang: BlogLang;
}): { lang: BlogLang; explicit: boolean } {
  const forced = parseBlogLang(input.query);
  if (forced) return { lang: forced, explicit: true };
  const cookieLang = input.manual ? parseBlogLang(input.cookieLang) : null;
  return { lang: cookieLang || input.browserLang, explicit: false };
}

export const DATE_LOCALE: Record<BlogLang, string> = { ru: "ru-RU", en: "en-US", kg: "ky-KG" };

export function formatBlogDate(iso: string | undefined | null, lang: BlogLang): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  try {
    return d.toLocaleDateString(DATE_LOCALE[lang], { year: "numeric", month: "long", day: "numeric" });
  } catch {
    return d.toISOString().slice(0, 10);
  }
}

export type BlogTexts = {
  home: string;
  blog: string;
  listTitle: string;
  listLead: string;
  listMetaTitle: string;
  listMetaDescription: string;
  empty: string;
  openChat: string;
  toc: string;
  tocAria: string;
  related: string;
  ctaTitle: string;
  ctaText: string;
  unavailable: string;
  /** Статья открыта на en/kg, а перевода ещё нет — показываем русскую. */
  onlyRussian: string;
  /** Подпись значка «RU» на карточке непереведённой статьи. */
  onlyRussianShort: string;
  langSwitch: string;
  langName: string;
  navChat: string;
  navPricing: string;
  navBlog: string;
  breadcrumbs: string;
  /** Страница «статьи нет» (404) вместо английской заглушки Next. */
  notFoundTitle: string;
  notFoundText: string;
  notFoundBack: string;
  /** Статья не загрузилась из-за сбоя API (error.tsx), а не «её нет». */
  errorTitle: string;
  errorText: string;
  errorRetry: string;
};

export const BLOG_TEXT: Record<BlogLang, BlogTexts> = {
  ru: {
    home: "Главная",
    blog: "Блог",
    listTitle: "Блог EsAI",
    listLead: "Гайды по нейросетям, разбор моделей и советы, как выжать максимум из ИИ.",
    listMetaTitle: "Блог — EsAI",
    listMetaDescription:
      "Статьи о нейросетях, ИИ-инструментах и о том, как использовать EsAI: ChatGPT, Claude, Gemini, DeepSeek и другие модели на русском и кыргызском.",
    empty: "Скоро здесь появятся статьи.",
    openChat: "Открыть чат",
    toc: "Содержание",
    tocAria: "Содержание статьи",
    related: "Похожие статьи",
    ctaTitle: "Попробуйте EsAI прямо сейчас",
    ctaText: "Все нейросети в одном чате — на русском и кыргызском. Начните бесплатно.",
    unavailable: "Содержимое статьи недоступно.",
    onlyRussian: "",
    onlyRussianShort: "",
    langSwitch: "Язык статьи",
    langName: "Русский",
    navChat: "Чат",
    navPricing: "Цены",
    navBlog: "Блог",
    breadcrumbs: "Навигация",
    notFoundTitle: "Статья не найдена",
    notFoundText: "Такой статьи нет или её сняли с публикации. Остальные статьи — в блоге.",
    notFoundBack: "Все статьи блога",
    errorTitle: "Не удалось загрузить статью",
    errorText: "Сервер сейчас не ответил. Обновите страницу через минуту — статья на месте.",
    errorRetry: "Обновить страницу",
  },
  en: {
    home: "Home",
    blog: "Blog",
    listTitle: "EsAI Blog",
    listLead: "Guides to AI models, model reviews and tips on getting the most out of AI.",
    listMetaTitle: "Blog — EsAI",
    listMetaDescription:
      "Articles about AI models and tools and how to use EsAI: ChatGPT, Claude, Gemini, DeepSeek and other models in English, Russian and Kyrgyz.",
    empty: "Articles are coming soon.",
    openChat: "Open chat",
    toc: "Contents",
    tocAria: "Article contents",
    related: "Related articles",
    ctaTitle: "Try EsAI right now",
    ctaText: "All AI models in one chat — in English, Russian and Kyrgyz. Start for free.",
    unavailable: "The article content is unavailable.",
    onlyRussian: "This article has not been translated into English yet, so it is shown in Russian.",
    onlyRussianShort: "Available in Russian only for now",
    langSwitch: "Article language",
    langName: "English",
    navChat: "Chat",
    navPricing: "Pricing",
    navBlog: "Blog",
    breadcrumbs: "Breadcrumbs",
    notFoundTitle: "Article not found",
    notFoundText: "This article does not exist or has been unpublished. Other articles are in the blog.",
    notFoundBack: "All blog articles",
    errorTitle: "Couldn’t load the article",
    errorText: "The server didn’t respond just now. Reload the page in a minute — the article is still here.",
    errorRetry: "Reload the page",
  },
  kg: {
    home: "Башкы бет",
    blog: "Блог",
    listTitle: "EsAI блогу",
    listLead: "Нейросеттер боюнча колдонмолор, моделдерди талдоо жана ЖИден эң көп пайда алуу боюнча кеңештер.",
    listMetaTitle: "Блог — EsAI",
    listMetaDescription:
      "Нейросеттер, ЖИ куралдары жана EsAIды кантип колдонуу жөнүндө макалалар: ChatGPT, Claude, Gemini, DeepSeek жана башка моделдер кыргыз, орус жана англис тилдеринде.",
    empty: "Жакында бул жерде макалалар пайда болот.",
    openChat: "Чатты ачуу",
    toc: "Мазмуну",
    tocAria: "Макаланын мазмуну",
    related: "Окшош макалалар",
    ctaTitle: "EsAIды азыр эле колдонуп көрүңүз",
    ctaText: "Бардык нейросеттер бир чатта — кыргыз, орус жана англис тилдеринде. Акысыз баштаңыз.",
    unavailable: "Макаланын мазмуну жеткиликсиз.",
    onlyRussian: "Бул макала азырынча кыргыз тилине которула элек, ошондуктан орусча көрсөтүлүп жатат.",
    onlyRussianShort: "Азырынча орус тилинде гана",
    langSwitch: "Макаланын тили",
    langName: "Кыргызча",
    navChat: "Чат",
    navPricing: "Баалар",
    navBlog: "Блог",
    breadcrumbs: "Навигация",
    notFoundTitle: "Макала табылган жок",
    notFoundText: "Мындай макала жок же ал жарыяланбай калган. Башка макалалар — блогдо.",
    notFoundBack: "Блогдун бардык макалалары",
    errorTitle: "Макаланы жүктөө мүмкүн болгон жок",
    errorText: "Сервер азыр жооп берген жок. Бир мүнөттөн кийин баракты жаңылаңыз — макала ордунда.",
    errorRetry: "Баракты жаңылоо",
  },
};

/** Поля статьи из /api/content/articles/, нужные здесь. */
export type BlogArticleFields = {
  slug?: string;
  title?: string;
  title_ru?: string;
  title_en?: string;
  title_kg?: string;
  excerpt?: string;
  excerpt_en?: string;
  excerpt_kg?: string;
  content?: string;
  content_ru?: string;
  content_en?: string;
  content_kg?: string;
  meta_title?: string;
  meta_description?: string;
  translated?: { en?: boolean; kg?: boolean } | null;
};

export type ArticleView = {
  /** Язык показанного текста. */
  lang: BlogLang;
  /** Язык посетителя. */
  wanted: BlogLang;
  /** Посетителю нужен en/kg, а перевода нет — показан русский текст. */
  fallback: boolean;
  title: string;
  excerpt: string;
  body: string;
  metaTitle: string;
  metaDescription: string;
};

const str = (v: unknown): string => (typeof v === "string" ? v.trim() : "");

/** Есть ли у статьи настоящий перевод на lang (русский есть всегда). */
export function hasTranslation(a: BlogArticleFields | null | undefined, lang: BlogLang): boolean {
  if (lang === "ru") return true;
  return Boolean(a?.translated && a.translated[lang]);
}

/** Языки, на которых статью можно открыть: ru и переведённые. */
export function availableLangs(a: BlogArticleFields | null | undefined): BlogLang[] {
  return BLOG_LANGS.filter((lang) => hasTranslation(a, lang));
}

/**
 * Начало текста статьи без Markdown — анонс, если его не написали отдельно.
 * Заголовки, картинки и код пропускает, ссылки оставляет текстом.
 */
export function excerptFrom(markdown: string | undefined | null, max = 180): string {
  const text = String(markdown || "")
    .replace(/\r\n?/g, "\n")
    .replace(/(```|~~~)[\s\S]*?\1/g, " ")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
    .replace(/<[^>]+>/g, " ")
    .replace(/^[ \t]{0,3}#{1,6}[ \t].*$/gm, " ")
    .replace(/^[ \t]*>[ \t]?/gm, "")
    .replace(/^[ \t]*(?:[-*+]|\d+[.)])[ \t]+/gm, "")
    .replace(/\|/g, " ")
    .replace(/:?-{3,}:?/g, " ")
    .replace(/[*_~`]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
  if (text.length <= max) return text;
  const cut = text.slice(0, max - 1);
  const space = cut.lastIndexOf(" ");
  return (space > max * 0.6 ? cut.slice(0, space) : cut).replace(/[\s,.;:—–-]+$/u, "") + "…";
}

/** Какой текст статьи показать посетителю с языком wanted. */
export function articleLangView(a: BlogArticleFields, wanted: BlogLang): ArticleView {
  const titleRu = str(a.title) || str(a.title_ru) || str(a.title_en) || str(a.title_kg);
  if (wanted !== "ru" && hasTranslation(a, wanted)) {
    const body = str(a[`content_${wanted}` as const]);
    const title = str(a[`title_${wanted}` as const]) || titleRu;
    const excerpt = str(a[`excerpt_${wanted}` as const]) || excerptFrom(body);
    return { lang: wanted, wanted, fallback: false, title, excerpt, body, metaTitle: title, metaDescription: excerpt };
  }
  const body = str(a.content) || str(a.content_ru);
  const excerpt = str(a.excerpt);
  return {
    lang: "ru",
    wanted,
    fallback: wanted !== "ru",
    title: titleRu,
    excerpt,
    body,
    metaTitle: str(a.meta_title) || titleRu,
    metaDescription: str(a.meta_description) || excerpt || excerptFrom(body),
  };
}

/** Адрес статьи; при явно выбранном языке он остаётся в ссылке (?lang=). */
export function blogHref(slug: string, lang: BlogLang, explicit: boolean): string {
  const path = slug ? `/blog/${encodeURIComponent(slug)}` : "/blog";
  return explicit ? `${path}?lang=${lang}` : path;
}

/** Адрес языковой версии для canonical и hreflang: у русской — без параметра. */
export function langUrl(path: string, lang: BlogLang): string {
  return lang === "ru" ? path : `${path}?lang=${lang}`;
}

/**
 * Языки блога, которые отдаём поисковикам (SEO 17.12.2026). Английские версии —
 * машинный перевод для посетителей не из Кыргызстана: в Search Console 324 адреса
 * ?lang=en|kg висели в «Обнаружена, не проиндексирована» и съедали обход сайта.
 * Английские закрыты noindex и убраны из hreflang и sitemap; кыргызские оставлены —
 * по кыргызским запросам почти нет конкурентов.
 */
export const INDEXED_BLOG_LANGS: readonly BlogLang[] = ["ru", "kg"];

export function isIndexedBlogLang(lang: BlogLang): boolean {
  return INDEXED_BLOG_LANGS.includes(lang);
}

/** Только индексируемые языки — для hreflang и карты сайта. */
export function indexedLangs(langs: readonly BlogLang[]): BlogLang[] {
  return langs.filter(isIndexedBlogLang);
}

/** hreflang-ссылки статьи или списка: русская, переведённые и x-default. */
export function hreflangMap(path: string, langs: readonly BlogLang[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const lang of langs) out[htmlLang(lang)] = langUrl(path, lang);
  out["x-default"] = path;
  return out;
}
