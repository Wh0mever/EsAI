import type { AuthReason } from "./cartoonTypes";

/**
 * Пояснение в окне входа мультстудии: какую строку перевода взять и с каким числом.
 *
 * Строки «character» и «tryon» — слова клиента (22.12.2026). Дневная норма
 * кредитов в «tryon» приходит из админки: её меняют (в тот же день — с 1 до 5),
 * а вписанное в текст число продолжало бы обещать старое.
 *
 * Кредиты обещаем, только если нормы хватает на примерку: она не копится изо дня
 * в день, а цена примерки живёт отдельно (наценка, курс). Норма неизвестна,
 * выключена или меньше цены — берём подпись из-под самой кнопки примерки.
 */
export function authNote(reason: AuthReason, dailyCredits = 0, tryOnPrice = 0): { key: string; count?: number } {
  if (reason === "character") return { key: "studio_ui.auth_note" };
  if (reason === "more") return { key: "studio_ui.auth_note_more" };
  if (reason === "draw") return { key: "studio_ui.auth_note_draw" };
  if (reason !== "tryon") return { key: "studio_ui.auth_note_keep" };
  return dailyCredits > 0 && dailyCredits >= tryOnPrice
    ? { key: "studio_ui.auth_note_tryon", count: dailyCredits }
    : { key: "studio_ui.try_on_note" };
}
