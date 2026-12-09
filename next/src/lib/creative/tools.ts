// Реестр 15 инструментов Creative Studio — на стороне сайта.
//
// Название, описание, категория и номер карточки меняются здесь, без правки
// логики: клиент ещё будет их двигать. Подписи — пространство `creative`
// (locales/*/creative.json, ключи tools.<id>.name / .desc); русский текст
// продублирован здесь как запасной, пока перевод не подгрузился.
//
// Модели поставщика здесь намеренно нет: этот файл уходит в браузер, а
// поставщика в интерфейсе не называем (ТЗ v8.1). Сопоставление карточка →
// модель живёт на сервере (этап B1), см. раздел 6 плана.
import type { CreativeCategory } from "@/lib/nav/menu";

export type ToolState = "soon" | "live";

export type CreativeTool = {
  /** адрес /creative/<id> */
  id: string;
  /** номер карточки на макете */
  n: number;
  cat: CreativeCategory;
  name: string;
  desc: string;
  /** что получает человек: картинку или видео */
  output: "image" | "video";
  /** превью карточки: базовый путь в /public без размера — рядом лежат <путь>-320.webp,
   *  -480.webp и -960.webp (16:9). null — заглушка по цвету категории. */
  img: string | null;
  state: ToolState;
  /** статья «Как пользоваться инструментом» в блоге: открывается в новой вкладке
   *  (Fara 09.12: у каждого инструмента своя статья, порядок карточек не меняется). */
  guide: string;
};

export const CREATIVE_TOOLS: CreativeTool[] = [
  { id: "motion-transfer", n: 1, cat: "video", output: "video", img: "/images/creative/tools/motion-transfer", state: "live",
    guide: "/blog/kak-ozhivit-foto-s-pomoshchyu-video-perenos-dvizheniya",
    name: "Перенос движения", desc: "Оживи персонажа из фото с помощью видео" },
  { id: "object-swap", n: 2, cat: "video", output: "video", img: "/images/creative/tools/object-swap", state: "live",
    guide: "/blog/kak-zamenit-predmet-v-video-s-pomoshchyu-ii",
    name: "Замена объекта", desc: "Замени любой объект в видео" },
  { id: "restyle", n: 3, cat: "video", output: "video", img: "/images/creative/tools/restyle", state: "live",
    guide: "/blog/kak-izmenit-stil-video-s-pomoshchyu-ii",
    name: "Изменение стиля", desc: "Преобразуй видео в другом стиле" },
  { id: "character-motion", n: 4, cat: "video", output: "video", img: "/images/creative/tools/character-motion", state: "live",
    guide: "/blog/kak-perenesti-dvizhenie-na-personazha-s-pomoshchyu-ii",
    name: "Движение персонажа", desc: "Задай новые движения персонажу" },
  { id: "item-swap", n: 5, cat: "video", output: "video", img: "/images/creative/tools/item-swap", state: "live",
    guide: "/blog/kak-zamenit-tovar-v-video-s-pomoshchyu-ii",
    name: "Замена предмета", desc: "Замени объект на другой (например, на товар)" },
  // Карточка 6: клиент 16.11 заменил «Перестилизацию видео» (дубль Restyle) на
  // рекламный генератор. Проверка 23.11: результат — картинки (реклама с текстом),
  // не ролик, поэтому output "image" и описание про картинки.
  { id: "ad-creative", n: 6, cat: "ads", output: "image", img: "/images/creative/tools/ad-creative", state: "live",
    guide: "/blog/kak-sozdat-reklamnyy-kreativ-s-pomoshchyu-ii",
    name: "Рекламный креатив", desc: "Готовые рекламные картинки для вашего товара" },
  { id: "photo-restyle", n: 7, cat: "image", output: "image", img: "/images/creative/tools/photo-restyle", state: "live",
    guide: "/blog/izmenit-stil-fotografii-s-pomoshchyu-ii",
    name: "Преобразование фото", desc: "Преврати фото в профессиональном стиле (студия, fashion, кино)" },
  { id: "text-to-image", n: 8, cat: "image", output: "image", img: "/images/creative/tools/text-to-image", state: "live",
    guide: "/blog/sozdanie-izobrazheniy-po-tekstovomu-opisaniyu",
    name: "Создание по описанию", desc: "Создай уникальное изображение по текстовому описанию" },
  // Описание по ответу клиента 16.11: это лист персонажа (изображение), не видео.
  { id: "virtual-blogger", n: 9, cat: "characters", output: "image", img: "/images/creative/tools/virtual-blogger", state: "live",
    guide: "/blog/kak-sozdat-virtualnogo-blogera-s-pomoshchyu-ii",
    name: "Виртуальный блогер", desc: "Создай лист виртуального персонажа: внешность, ракурсы и образы" },
  { id: "consistent-character", n: 10, cat: "characters", output: "image", img: "/images/creative/tools/consistent-character", state: "live",
    guide: "/blog/kak-sozdat-postoyannogo-ai-personazha-sohranit-vneshnost",
    name: "Постоянный персонаж", desc: "Создай героя в разных образах и локациях" },
  { id: "portrait", n: 11, cat: "image", output: "image", img: "/images/creative/tools/portrait", state: "live",
    guide: "/blog/fotorealistichnyy-portret-s-pomoshchyu-ii",
    name: "Фотореалистичный портрет", desc: "Создай реалистичный портрет студийного качества" },
  { id: "ad-campaign", n: 12, cat: "ads", output: "image", img: "/images/creative/tools/ad-campaign", state: "live",
    guide: "/blog/sozdat-reklamnuyu-kampaniyu-s-pomoshchyu-ii",
    name: "Рекламная кампания", desc: "Серия готовых визуалов для продвижения товара" },
  { id: "ad-poster", n: 13, cat: "ads", output: "image", img: "/images/creative/tools/ad-poster", state: "live",
    guide: "/blog/kak-sozdat-reklamnyy-poster-s-pomoshchyu-ii",
    name: "Рекламный постер", desc: "Создай эффектный постер с текстом и брендингом" },
  { id: "product-ad", n: 14, cat: "ads", output: "image", img: "/images/creative/tools/product-ad", state: "live",
    guide: "/blog/predmetnaya-reklama-s-pomoshchyu-ii",
    name: "Премиальная предметная реклама", desc: "Рекламный кадр товара с динамикой и светом" },
  { id: "script-to-video", n: 15, cat: "video", output: "video", img: "/images/creative/tools/script-to-video", state: "live",
    guide: "/blog/sozdat-video-po-stsenariyu-s-pomoshchyu-ii",
    name: "Сценарий в видео", desc: "Преврати идею или сценарий в готовое видео" },
];

export const toolById = (id: string) => CREATIVE_TOOLS.find((t) => t.id === id);

export const isCategory = (v: string | null | undefined): v is CreativeCategory =>
  v === "video" || v === "image" || v === "characters" || v === "ads";
