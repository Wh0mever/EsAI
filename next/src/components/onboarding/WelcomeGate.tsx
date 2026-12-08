"use client";

import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { getToken } from "@/tools/fetchData";
import { clearWelcome, readWelcome } from "./welcomeFlag";

// Само окно (картинка, значки, тексты) грузится только тому, кому его
// показывать: главная — самая посещаемая страница, лишний код ей ни к чему.
const WelcomeHeroModal = dynamic(() => import("./WelcomeHeroModal"), { ssr: false });

/**
 * Приветственное окно после первой регистрации (ТЗ Fara 05.12.2026).
 * Показывается один раз: флаг снимается в момент показа, и ни «Позже», ни
 * крестик его не вернут. Без входа не показываем — окно обещает кредиты на
 * счету, а у гостя счёта нет.
 */
export default function WelcomeGate() {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const state = readWelcome();
    if (state === "stale") {
      clearWelcome();
      return;
    }
    if (state !== "show" || !getToken("access")) return;
    // Небольшая пауза: страница успевает отрисоваться, окно не дёргает первый экран.
    const id = window.setTimeout(() => {
      clearWelcome();
      setOpen(true);
    }, 450);
    return () => window.clearTimeout(id);
  }, []);

  if (!open) return null;
  return <WelcomeHeroModal onClose={() => setOpen(false)} />;
}
