/**
 * Загрузка своего героя: можно ли отправлять файл и что показать, если сервер отказал.
 *
 * Отдельно от карточек, чтобы проверять тестом: гость загружает фото без входа (ТЗ Fara
 * 22.12.2026), и отказ «нужен вход» должен открыть окно, а не строку с ошибкой.
 */
import type { ApiRefusal, AuthReason } from "../cartoonTypes";

/** Столько принимает сервер (core/vstudio/assets.py): тяжелее — говорим сразу, не гоняя файл по сети. */
export const HERO_FILE_MAX = 15 * 1024 * 1024;

export type HeroErrorKey =
  | "studio_ui.err_upload"
  | "studio_ui.err_photo_bad"
  | "studio_ui.err_photo_big"
  | "studio_ui.err_photo_pixels"
  | "studio_ui.err_photo_busy";

/** auth — позвать окно входа с этим поводом; error — строка под лентой (text — слова сервера). */
export type HeroUploadRefusal = { auth: AuthReason } | { error: HeroErrorKey; text?: string };

const BY_CODE: Record<string, HeroErrorKey> = {
  bad_image: "studio_ui.err_photo_bad",
  file_too_large: "studio_ui.err_photo_big",
  too_many_pixels: "studio_ui.err_photo_pixels",
};

export function heroUploadRefusal(lang: string, status: number, body: unknown): HeroUploadRefusal {
  const b = (body && typeof body === "object" ? body : {}) as NonNullable<ApiRefusal> & { error_code?: unknown };
  // «Уже есть N своих героев» — сказать, что они сохранятся; остальные поводы — прежнее окно.
  if (b.need_auth || status === 401) return { auth: b.reason === "device_limit" ? "more" : "character" };
  // Сервер занят другими фото или запросов слишком много: код и слова у этих ответов разные.
  if (status === 429) return { error: "studio_ui.err_photo_busy" };
  // 413 отвечает nginx, своего текста у него нет.
  const key = status === 413 ? "studio_ui.err_photo_big" : BY_CODE[String(b.error_code ?? "")] ?? "studio_ui.err_upload";
  const text = typeof b.detail === "string" ? b.detail.trim() : "";
  // Слова сервера точнее, но они только русские.
  return text && lang.toLowerCase().startsWith("ru") ? { error: key, text } : { error: key };
}
