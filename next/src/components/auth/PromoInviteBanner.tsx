"use client";

import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import Cookies from "js-cookie";
import { fetchData } from "@/tools/fetchData";

/**
 * Страница входа, пришли по ссылке с промокодом (?promo=КОД или сохранённая cookie
 * esai_promo): показать, что даёт код — «скидка 15% после регистрации на 7 дней».
 * Сам код применяет сервер при регистрации (users.services.maybe_activate_promo_on_signup).
 */
type Info =
  | { valid: false }
  | { valid: true; kind: "discount"; code: string; percent: number; days: number; new_users_only: boolean }
  | { valid: true; kind: "credits"; code: string; credits: number; new_users_only: boolean };

export default function PromoInviteBanner() {
  const { t } = useTranslation("common");
  const [info, setInfo] = useState<Info | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      let code = "";
      try {
        code = (new URLSearchParams(window.location.search).get("promo") || Cookies.get("esai_promo") || "").trim();
      } catch {
        code = "";
      }
      if (!code) return;
      const res = await fetchData<Info>(`users/promo/info/?code=${encodeURIComponent(code)}`, "GET", null, false);
      if (alive && res.ok && res.data) setInfo(res.data);
    })();
    return () => {
      alive = false;
    };
  }, []);

  if (!info || !info.valid) return null;
  const text =
    info.kind === "discount"
      ? t("auth.promo_invite_discount", {
          percent: info.percent,
          days: info.days,
          defaultValue: "Скидка {{percent}}% на покупку кредитов — войдите или зарегистрируйтесь, и она будет действовать {{days}} дн.",
        })
      : t("auth.promo_invite_credits", {
          credits: info.credits,
          defaultValue: "+{{credits}} кредитов по промокоду — войдите или зарегистрируйтесь, и они придут на баланс.",
        });
  return (
    <div role="status" className="flex items-start gap-3 rounded-2xl border border-accent bg-accent/15 px-4 py-3 text-left">
      <span aria-hidden="true" className="text-2xl leading-none">
        🎁
      </span>
      <div className="min-w-0">
        <p className="text-sm font-semibold leading-snug text-foreground">{text}</p>
        <p className="mt-0.5 text-xs text-muted">
          {t("auth.promo_invite_code", { code: info.code, defaultValue: "Промокод {{code}} уже подставлен." })}
          {info.kind === "discount" &&
            " " + t("auth.promo_invite_kgs", { defaultValue: "Скидка — на один пакет при оплате в сомах." })}
        </p>
      </div>
    </div>
  );
}
