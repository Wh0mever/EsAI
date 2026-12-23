"use client";

import { useSyncExternalStore } from "react";
import { isInstagramWindow } from "@/lib/auth/inInstagram";

const noopSubscribe = () => () => {};
const inInstagram = () => isInstagramWindow(navigator.userAgent);
const onServer = () => false;

/**
 * true — кнопку Google показываем последней, под Telegram и кодом на почту: мы в окне
 * Instagram (lib/auth/inInstagram). Страницы входа рисуются в браузере, поэтому нужный
 * порядок стоит с первого кадра и кнопки не прыгают под пальцем.
 */
export function useGoogleLast(): boolean {
  return useSyncExternalStore(noopSubscribe, inInstagram, onServer);
}
