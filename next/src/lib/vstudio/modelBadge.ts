/**
 * Метка модели («Лучший баланс», «Для соцсетей») приходит из админки одним русским текстом и на
 * английском и кыргызском сайте показывалась по-русски. Известные метки переводим; своя, которой
 * в списке нет, показывается как написана.
 */
const KEYS: Record<string, string> = {
  "Быстрая генерация": "fast",
  "Лучший баланс": "balanced",
  "Реалистичное видео": "realistic",
  "Максимальное качество": "max",
  "Для соцсетей": "social",
  "Длинные ролики": "long",
  "Универсальная модель": "universal",
  "Редактирование": "edit",
};

type Translate = (key: string, options?: Record<string, unknown>) => unknown;

export function modelBadgeText(t: Translate, badge: string | null | undefined): string {
  const text = (badge || "").trim();
  const key = KEYS[text];
  return key ? String(t(`settings.modelBadge.${key}`, { defaultValue: text })) : text;
}
