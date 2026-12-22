/**
 * Герой и сцена, на которых человек ушёл из мультстудии — на вход или за кредитами.
 *
 * Окна «Посмотрите своего героя в сцене» и «Не хватает кредитов» уводят на другую
 * страницу, а студия потом открывалась заново: с героем последнего мультфильма или
 * вовсе без героя, и с начала каталога. Выбранное приходилось искать ещё раз, хотя
 * окно обещало «продолжите с этого же места» (аудит 22.12.2026).
 *
 * Запись одна — последний шаг. Возвращаем её один раз: дальше студия открывается
 * как обычно, на последнем мультфильме.
 */
export type StudioReturn = {
  /** Выбранный герой; null — не выбран. */
  hero: number | null;
  /** Сцена библиотеки, в которой хотели увидеть героя; null — ушли с другого места. */
  scene: number | null;
  /** Начали новый мультфильм: прежний не открываем, иначе сцену добавили бы в него. */
  fresh?: boolean;
};

const KEY = "esai.studio.return.v1";
/** Сутки: вход и оплата занимают минуты, а вчерашний выбор — уже не «то же место». */
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

function id(value: unknown): number | null {
  const n = Number(value);
  return Number.isInteger(n) && n > 0 ? n : null;
}

export function parseStudioReturn(raw: string | null, now: number): StudioReturn | null {
  if (!raw) return null;
  try {
    const saved = JSON.parse(raw) as { hero?: unknown; scene?: unknown; fresh?: unknown; at?: unknown } | null;
    const age = now - Number(saved?.at);
    if (!saved || !Number.isFinite(age) || Math.abs(age) >= MAX_AGE_MS) return null;
    const hero = id(saved.hero);
    const scene = id(saved.scene);
    const fresh = saved.fresh === true;
    return hero || scene || fresh ? { hero, scene, ...(fresh ? { fresh } : {}) } : null;
  } catch {
    return null;
  }
}

export function rememberStudioReturn(hero: number | null, scene: number | null = null, fresh = false): void {
  if (!hero && !scene && !fresh) {
    forgetStudioReturn();
    return;
  }
  try {
    window.localStorage.setItem(KEY, JSON.stringify({ hero, scene, fresh, at: Date.now() }));
  } catch {
    // Приватный режим: после входа героя придётся выбрать ещё раз — как раньше.
  }
}

export function readStudioReturn(now = Date.now()): StudioReturn | null {
  try {
    return parseStudioReturn(window.localStorage.getItem(KEY), now);
  } catch {
    return null;
  }
}

export function forgetStudioReturn(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {}
}

/** Сцена, на которой человек остановился, — первой: искать её по каталогу не нужно. */
export function sceneFirst<P extends { id: number }>(list: P[], all: P[], sceneId: number | null): P[] {
  if (sceneId === null) return list;
  const scene = all.find((p) => p.id === sceneId);
  return scene ? [scene, ...list.filter((p) => p.id !== sceneId)] : list;
}
