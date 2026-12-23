"use client";

import { useTranslation } from "react-i18next";
import { CHAT_PATH } from "@/lib/nav/paths";
import Link from "next/link";
import { Modal } from "@/components/dialog/Dialog";
import { FiLock } from "react-icons/fi";
import SocialAuthButtons from "@/components/auth/SocialAuthButtons";
import { useGoogleLast } from "@/components/auth/useGoogleLast";
import { useBonusSettings } from "@/hooks/useBonusSettings";

type Props = {
  open: boolean;
  onClose: () => void;
};

/**
 * GuestLimitModal — shown when the chat backend returns HTTP 401
 * { error: "guest_limit_reached" }. Invites the guest to sign in with
 * Google or Telegram to continue (reuses SocialAuthButtons).
 */
export default function GuestLimitModal({ open, onClose }: Props) {
  const { t } = useTranslation("common");
  const bonus = useBonusSettings();
  // Внутри Instagram: Telegram, ссылка на вход по почте и только потом Google.
  const googleLast = useGoogleLast();
  return (
    <Modal
      title={t("guest.limit_title", { defaultValue: "Продолжим? 🎁" })}
      open={open}
      onClose={onClose}
      size="sm"
    >
      <div className="p-2 text-center">
        <div className="mx-auto w-12 h-12 rounded-full bg-accent-soft text-accent grid place-items-center text-2xl mb-3">
          <FiLock />
        </div>
        <p className="text-sm text-muted mb-5">
          {bonus.loaded && bonus.daily_free_credits > 0
            ? t("guest.limit_desc", {
                count: bonus.daily_free_credits,
                defaultValue:
                  "Войдите — и получайте до {{count}} бесплатных кредитов каждый день. Без карты, без подписки.",
              })
            : t("guest.limit_desc_plain", {
                defaultValue:
                  "Войдите — и получайте бесплатные кредиты каждый день. Без карты, без подписки.",
              })}
        </p>

        <SocialAuthButtons show={googleLast ? "telegram" : "both"} />

        <Link
          href={`/auth/signin?next=${encodeURIComponent(CHAT_PATH)}`}
          className="mt-4 inline-block text-sm text-accent-strong hover:text-accent transition-colors"
        >
          {t("guest.more_login_options", { defaultValue: "Все способы входа (Email)" })}
        </Link>

        {googleLast && (
          <div className="mt-4">
            <SocialAuthButtons show="google" />
          </div>
        )}
      </div>
    </Modal>
  );
}
