/**
 * Отказ, который сочинил Cloudflare, а не наш сервер (502/504/52x на краю сети).
 *
 * На запрос с Accept: application/json Cloudflare отвечает своим JSON с полем
 * detail по-английски («The origin web server returned an invalid or incomplete
 * response…»). Код вида `d?.detail || t("…")` показывал его человеку как есть
 * (жалоба Fara 05.12.2026). Такое тело заменяем пометкой без текста — тогда
 * везде срабатывает свой переведённый текст.
 */
export type EdgeErrorBody = { edge_error: true; status: number };

export function isEdgeError(data: unknown): boolean {
  if (!data || typeof data !== "object" || Array.isArray(data)) return false;
  const d = data as Record<string, unknown>;
  if (d.cloudflare_error === true) return true;
  return typeof d.type === "string" && /(^|\/\/|\.)cloudflare\.com\//i.test(d.type);
}

export function stripEdgeError<T>(data: T, status: number): T | EdgeErrorBody {
  return isEdgeError(data) ? { edge_error: true, status } : data;
}

/**
 * Настоящий код нашего ответа. Сервер шлёт свои 502/504 через Cloudflare как 503
 * с заголовком X-Origin-Status (core/core/api_status.py) — иначе Cloudflare
 * подменил бы тело своим. Здесь код возвращается на место: логика, которая
 * отличает 502 от 503 («голоса недоступны» и «сбой провайдера»), работает
 * как раньше, но уже с нашим текстом.
 */
const ORIGIN_CODES = new Set([502, 504]);

export function originStatus(status: number, headers?: { get(name: string): string | null } | null): number {
  if (status !== 503 || !headers) return status;
  const raw = Number(headers.get("X-Origin-Status"));
  return ORIGIN_CODES.has(raw) ? raw : status;
}
