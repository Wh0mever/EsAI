"use client";

import dynamic from "next/dynamic";
import { useCallback, useEffect, useState } from "react";
import { fetchData, getToken } from "@/tools/fetchData";
import { clearWelcome, readWelcome } from "./welcomeFlag";
import type { WelcomeStart } from "./WelcomeHeroModal";

// Само окно (картинка, значки, тексты) грузится только тому, кому его
// показывать: главная — самая посещаемая страница, лишний код ей ни к чему.
const WelcomeHeroModal = dynamic(() => import("./WelcomeHeroModal"), { ssr: false });

/** Страница успевает отрисоваться, окно не дёргает первый экран. */
const PAUSE_MS = 450;
/** Сколько самое большее ждём ответ студии: сеть бывает любой, а окно обещано. */
const START_WAIT_MS = 1500;

const pause = (ms: number) => new Promise<null>((done) => window.setTimeout(() => done(null), ms));

/**
 * Приветственное окно после первой регистрации (ТЗ Fara 05.12.2026).
 * Показывается один раз: флаг снимается, когда окно закрыли или оно пробыло на
 * экране три секунды (WelcomeHeroModal). Ушли со страницы раньше, чем окно
 * загрузилось, — покажется в следующий раз. Без входа не показываем — окно
 * обещает кредиты на счету, а у гостя счёта нет.
 *
 * Героя человек мог загрузить ещё до регистрации (ТЗ Fara 22.12.2026) — спрашиваем
 * об этом до показа: звать «загрузи фото» снова нельзя, а менять текст в открытом
 * окне — тем более. Ответа нет — обычное окно.
 */
export default function WelcomeGate() {
  const [open, setOpen] = useState(false);
  const [start, setStart] = useState<WelcomeStart | null>(null);

  useEffect(() => {
    const state = readWelcome();
    if (state === "stale") {
      clearWelcome();
      return;
    }
    if (state !== "show" || !getToken("access")) return;
    let alive = true;
    const asked = fetchData<WelcomeStart>("cartoon/start/", "GET", null, true).catch(() => null);
    void Promise.all([Promise.race([asked, pause(START_WAIT_MS)]), pause(PAUSE_MS)]).then(([answer]) => {
      if (!alive) return;
      setStart(answer?.ok ? answer.data : null);
      setOpen(true);
    });
    return () => {
      alive = false;
    };
  }, []);

  // Одна и та же функция на все отрисовки: окно вешает на неё обработчик клавиш.
  const close = useCallback(() => {
    clearWelcome();
    setOpen(false);
  }, []);

  if (!open) return null;
  return <WelcomeHeroModal start={start} onClose={close} />;
}
