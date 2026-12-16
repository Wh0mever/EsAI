// Язык статей блога (lang.ts): какой текст показать, подписи, ссылки и hreflang.
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/blog/lang.test.mjs
import "../vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";

const b = await import("./lang.ts");

const RU_BODY = "# Как сделать видео\n\nЗагрузите фото в [студию](https://esai.kg/video-studio) и опишите движение.";
const EN_BODY = "# How to make a video\n\nUpload a photo to the [studio](https://esai.kg/video-studio) and describe the motion.";

const article = (extra = {}) => ({
  slug: "kak-sdelat-video",
  title_ru: "Как сделать видео",
  title_en: "How to make a video",
  title_kg: "Видеону кантип жасоо керек",
  excerpt: "Коротко о главном.",
  content_ru: RU_BODY,
  content_en: EN_BODY,
  content_kg: "This article is currently available in Russian.",
  translated: { en: true, kg: false },
  ...extra,
});

test("перевод есть — статья на языке посетителя", () => {
  const v = b.articleLangView(article({ excerpt_en: "In short." }), "en");
  assert.equal(v.lang, "en");
  assert.equal(v.fallback, false);
  assert.equal(v.title, "How to make a video");
  assert.equal(v.body, EN_BODY);
  assert.equal(v.excerpt, "In short.");
  assert.deepEqual([v.metaTitle, v.metaDescription], ["How to make a video", "In short."]);
});

test("анонса на языке нет — берём начало переведённого текста", () => {
  const v = b.articleLangView(article(), "en");
  assert.equal(v.excerpt, "Upload a photo to the studio and describe the motion.");
});

test("перевода нет — русская статья с пометкой", () => {
  const v = b.articleLangView(article(), "kg");
  assert.equal(v.lang, "ru");
  assert.equal(v.fallback, true);
  assert.equal(v.title, "Как сделать видео");
  assert.equal(v.body, RU_BODY);
  // Старый сервер без поля translated — тоже русская.
  const old = b.articleLangView(article({ translated: undefined }), "en");
  assert.deepEqual([old.lang, old.fallback], ["ru", true]);
});

test("русская версия: SEO-поля и запасной анонс", () => {
  const v = b.articleLangView(article({ meta_title: "SEO", meta_description: "" }), "ru");
  assert.deepEqual([v.lang, v.fallback, v.metaTitle, v.metaDescription], ["ru", false, "SEO", "Коротко о главном."]);
  const bare = b.articleLangView(article({ excerpt: "" }), "ru");
  assert.equal(bare.metaDescription, "Загрузите фото в студию и опишите движение.");
});

test("в списке (без текста) переведённая карточка не падает", () => {
  const v = b.articleLangView(article({ content_en: undefined, content_ru: undefined }), "en");
  assert.deepEqual([v.lang, v.title, v.excerpt], ["en", "How to make a video", ""]);
});

test("excerptFrom снимает Markdown и режет по слову", () => {
  const md = "## Шаг 1\n\n- **Жирный** пункт и `код`\n\n| a | b |\n|---|---|\n\n![x](/a.png)\n\n```js\nlet a\n```\n\nТекст.";
  assert.equal(b.excerptFrom(md), "Жирный пункт и код a b Текст.");
  const long = b.excerptFrom("слово ".repeat(80), 50);
  assert.ok(long.length <= 50, long);
  assert.ok(long.endsWith("слово…"), long);
  assert.equal(b.excerptFrom(""), "");
});

test("язык: ?lang= важнее cookie, ручной выбор важнее браузера", () => {
  assert.deepEqual(b.pickBlogLang({ query: "en", manual: true, cookieLang: "kg", browserLang: "ru" }), { lang: "en", explicit: true });
  assert.deepEqual(b.pickBlogLang({ query: "ky", browserLang: "ru" }), { lang: "kg", explicit: true });
  assert.deepEqual(b.pickBlogLang({ query: "de", manual: true, cookieLang: "kg", browserLang: "en" }), { lang: "kg", explicit: false });
  // cookie без отметки ручного выбора не считается (так же в app/layout.tsx)
  assert.deepEqual(b.pickBlogLang({ manual: false, cookieLang: "kg", browserLang: "en" }), { lang: "en", explicit: false });
  assert.deepEqual(b.pickBlogLang({ query: ["kg", "en"], browserLang: "ru" }), { lang: "kg", explicit: true });
});

test("ссылки, canonical и hreflang", () => {
  assert.equal(b.blogHref("slug", "en", true), "/blog/slug?lang=en");
  assert.equal(b.blogHref("slug", "ru", true), "/blog/slug?lang=ru");
  assert.equal(b.blogHref("slug", "kg", false), "/blog/slug");
  assert.equal(b.langUrl("/blog/slug", "ru"), "/blog/slug");
  assert.equal(b.langUrl("/blog/slug", "kg"), "/blog/slug?lang=kg");
  assert.deepEqual(b.hreflangMap("/blog/slug", b.availableLangs(article())), {
    ru: "/blog/slug",
    en: "/blog/slug?lang=en",
    "x-default": "/blog/slug",
  });
  assert.equal(b.htmlLang("kg"), "ky");
});

test("в поиск идут только русская и кыргызская версии", () => {
  assert.equal(b.isIndexedBlogLang("ru"), true);
  assert.equal(b.isIndexedBlogLang("kg"), true);
  assert.equal(b.isIndexedBlogLang("en"), false);
  assert.deepEqual(b.indexedLangs(["ru", "en", "kg"]), ["ru", "kg"]);
  assert.deepEqual(b.hreflangMap("/blog/slug", b.indexedLangs(b.availableLangs(article()))), {
    ru: "/blog/slug",
    "x-default": "/blog/slug",
  });
});

test("даты по языку", () => {
  const iso = "2026-12-10T10:00:00Z";
  assert.match(b.formatBlogDate(iso, "ru"), /декабря 2026/);
  assert.match(b.formatBlogDate(iso, "en"), /December 10, 2026/);
  assert.match(b.formatBlogDate(iso, "kg"), /декабрь/);
  assert.equal(b.formatBlogDate("nope", "en"), "");
});

test("подписи есть на всех трёх языках", () => {
  const keys = Object.keys(b.BLOG_TEXT.ru).sort();
  for (const lang of ["en", "kg"]) {
    assert.deepEqual(Object.keys(b.BLOG_TEXT[lang]).sort(), keys, lang);
    for (const [key, value] of Object.entries(b.BLOG_TEXT[lang])) assert.ok(value, `${lang}.${key}`);
  }
});
