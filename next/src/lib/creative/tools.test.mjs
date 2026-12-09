// Реестр 15 инструментов Creative Studio: порядок карточек и статьи «Как пользоваться» (Fara 09.12).
// Запуск (Node 22.6+):  node --experimental-strip-types --test src/lib/creative/tools.test.mjs
import "../vstudio/nodeTsHooks.mjs";
import { test } from "node:test";
import assert from "node:assert/strict";
import { CREATIVE_TOOLS } from "./tools.ts";

// Список из сообщения Fara 09.12 8:15 — порядок и статья у каждого.
const FARA = [
  ["Перенос движения", "kak-ozhivit-foto-s-pomoshchyu-video-perenos-dvizheniya"],
  ["Замена объекта", "kak-zamenit-predmet-v-video-s-pomoshchyu-ii"],
  ["Изменение стиля", "kak-izmenit-stil-video-s-pomoshchyu-ii"],
  ["Движение персонажа", "kak-perenesti-dvizhenie-na-personazha-s-pomoshchyu-ii"],
  ["Замена предмета", "kak-zamenit-tovar-v-video-s-pomoshchyu-ii"],
  ["Рекламный креатив", "kak-sozdat-reklamnyy-kreativ-s-pomoshchyu-ii"],
  ["Преобразование фото", "izmenit-stil-fotografii-s-pomoshchyu-ii"],
  ["Создание по описанию", "sozdanie-izobrazheniy-po-tekstovomu-opisaniyu"],
  ["Виртуальный блогер", "kak-sozdat-virtualnogo-blogera-s-pomoshchyu-ii"],
  ["Постоянный персонаж", "kak-sozdat-postoyannogo-ai-personazha-sohranit-vneshnost"],
  ["Фотореалистичный портрет", "fotorealistichnyy-portret-s-pomoshchyu-ii"],
  ["Рекламная кампания", "sozdat-reklamnuyu-kampaniyu-s-pomoshchyu-ii"],
  ["Рекламный постер", "kak-sozdat-reklamnyy-poster-s-pomoshchyu-ii"],
  ["Премиальная предметная реклама", "predmetnaya-reklama-s-pomoshchyu-ii"],
  ["Сценарий в видео", "sozdat-video-po-stsenariyu-s-pomoshchyu-ii"],
];

test("порядок карточек не изменился: 15 инструментов, номера 1–15 по списку", () => {
  assert.equal(CREATIVE_TOOLS.length, 15);
  CREATIVE_TOOLS.forEach((t, i) => {
    assert.equal(t.n, i + 1, t.id);
    assert.equal(t.name, FARA[i][0], `карточка ${i + 1}`);
  });
});

test("у каждого инструмента своя статья из списка Fara", () => {
  CREATIVE_TOOLS.forEach((t, i) => {
    assert.equal(t.guide, `/blog/${FARA[i][1]}`, t.id);
  });
  assert.equal(new Set(CREATIVE_TOOLS.map((t) => t.guide)).size, 15, "статьи не повторяются");
});
