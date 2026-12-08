'use client';

import "@/assets/style.scss";
import Link from "next/link";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { FiArrowRight, FiCheck } from "react-icons/fi";
import Breadcrumb from "@/components/global/AnimatedCircleBg";
import { CREATIVE_NAV, VSTUDIO_NAV } from "@/lib/nav/menu";
import { CHAT_PATH, CREATIVE_PATH } from "@/lib/nav/paths";

type Group = { title: string; items: { name: string; text: string }[] };

const list = (value: unknown): string[] => (Array.isArray(value) ? value.filter((x) => typeof x === "string") : []);

/**
 * «О нас» — текст клиента от 05.12.2026: кто мы → пять направлений платформы
 * (у каждого — ссылка в сам раздел) → единый баланс → как развиваемся.
 * Цвета на токенах темы — страница читается и в светлой, и в тёмной теме.
 */
export default function About() {
	const { t } = useTranslation("common");
	const arr = (key: string) => list(t(key, { returnObjects: true }));
	const groups = (t("about.s2_groups", { returnObjects: true }) as Group[]) || [];

	// Ссылка в раздел — только если он открыт всем (флаги меню).
	const sections: { n: number; key: string; href?: string; extra?: ReactNode }[] = [
		{ n: 1, key: "s1", href: CHAT_PATH },
		{
			n: 2,
			key: "s2",
			href: CREATIVE_NAV ? CREATIVE_PATH : undefined,
			extra: Array.isArray(groups) && groups.length > 0 && (
				<div className="mt-5">
					<p className="font-semibold text-foreground">{t("about.s2_list_title")}</p>
					<div className="mt-3 grid gap-3 md:grid-cols-3">
						{groups.map((g, gi) => {
							const start = groups.slice(0, gi).reduce((sum, x) => sum + (x.items?.length || 0), 0);
							return (
								<div key={gi} className="rounded-2xl border border-border bg-surface-2/60 p-4">
									<p className="text-sm font-semibold text-foreground">{g.title}</p>
									<ol className="mt-3 space-y-2.5">
										{(g.items || []).map((it, i) => (
											<li key={i} className="flex gap-2.5 text-sm leading-snug">
												<span
													aria-hidden
													className="mt-px grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-accent/15 px-1 text-[11px] font-bold tabular-nums text-accent-strong"
												>
													{start + i + 1}
												</span>
												<span className="text-muted">
													<span className="font-medium text-foreground">{it.name}</span> — {it.text}
												</span>
											</li>
										))}
									</ol>
								</div>
							);
						})}
					</div>
					<p className="mt-4 text-muted leading-relaxed">{t("about.s2_after")}</p>
				</div>
			),
		},
		{ n: 3, key: "s3", href: "/studio" },
		{ n: 4, key: "s4", href: VSTUDIO_NAV ? "/video-studio" : undefined },
		{ n: 5, key: "s5" },
	];

	return (
		<main className="relative mx-auto overflow-hidden pt-80">
			<Breadcrumb />

			<section className="mx-auto max-w-4xl px-4 py-10">
				<h1 className="pb-5 text-center text-3xl font-bold sm:text-4xl">{t("about.title")}</h1>
				<p className="mx-auto max-w-2xl text-center text-xl font-semibold leading-snug text-foreground sm:text-2xl">
					{t("about.lead")}
				</p>
				<div className="mx-auto mt-6 max-w-3xl space-y-4 leading-relaxed text-muted">
					{arr("about.intro").map((p, i) => (
						<p key={i}>{p}</p>
					))}
				</div>

				<h2 className="pt-14 text-center text-2xl font-bold sm:text-3xl">{t("about.platform_title")}</h2>
				<ol className="mt-6 space-y-4">
					{sections.map((s) => (
						<li key={s.key} className="rounded-3xl border border-border bg-surface p-5 sm:p-7">
							<div className="flex items-start gap-4">
								<span
									aria-hidden
									className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-accent text-lg font-extrabold text-on-accent"
								>
									{s.n}
								</span>
								<div className="min-w-0 flex-1">
									<h3 className="text-lg font-bold leading-snug text-foreground sm:text-xl">{t(`about.${s.key}_title`)}</h3>
									<div className="mt-3 space-y-3 leading-relaxed text-muted">
										{arr(`about.${s.key}_text`).map((p, i) => (
											<p key={i}>{p}</p>
										))}
									</div>
									{s.extra}
									{s.href && (
										<Link
											href={s.href}
											className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full border border-border px-4 text-sm font-semibold text-foreground transition-colors hover:border-accent/60 hover:bg-surface-2"
										>
											{t(`about.${s.key}_link`)}
											<FiArrowRight aria-hidden className="text-accent-strong" />
										</Link>
									)}
								</div>
							</div>
						</li>
					))}
				</ol>

				<section className="mt-14 rounded-3xl border border-accent/40 bg-accent/[0.07] p-5 sm:p-8">
					<h2 className="text-2xl font-bold">{t("about.balance_title")}</h2>
					<div className="mt-3 space-y-3 leading-relaxed text-muted">
						{arr("about.balance_text").map((p, i) => (
							<p key={i}>{p}</p>
						))}
					</div>
					<ul className="mt-5 grid gap-2.5 sm:grid-cols-2">
						{arr("about.balance_points").map((p, i) => (
							<li key={i} className="flex items-start gap-2.5 text-foreground">
								<span aria-hidden className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full bg-accent text-on-accent">
									<FiCheck className="h-3 w-3" />
								</span>
								<span>{p}</span>
							</li>
						))}
					</ul>
					<p className="mt-5 font-medium text-foreground">{t("about.balance_after")}</p>
					<Link
						href="/pricing"
						className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full bg-accent px-5 text-sm font-semibold text-on-accent transition-colors hover:bg-accent-strong"
					>
						{t("about.balance_link")}
						<FiArrowRight aria-hidden />
					</Link>
				</section>

				<section className="mt-14">
					<h2 className="text-2xl font-bold">{t("about.grow_title")}</h2>
					<div className="mt-3 space-y-3 leading-relaxed text-muted">
						{arr("about.grow_text").map((p, i) => (
							<p key={i}>{p}</p>
						))}
					</div>
					<p className="mt-4 font-medium text-foreground">{t("about.grow_after")}</p>
					<Link
						href="/contact-us"
						className="mt-4 inline-flex min-h-11 items-center gap-2 rounded-full border border-border px-4 text-sm font-semibold text-foreground transition-colors hover:border-accent/60 hover:bg-surface-2"
					>
						{t("about.grow_link")}
						<FiArrowRight aria-hidden className="text-accent-strong" />
					</Link>
				</section>

				<p className="mx-auto mt-16 max-w-3xl text-balance text-center text-xl font-bold leading-snug text-foreground sm:text-2xl">
					{t("about.tagline")}
				</p>
			</section>
		</main>
	);
}
