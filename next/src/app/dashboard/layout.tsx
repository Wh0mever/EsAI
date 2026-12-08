import type { Metadata } from "next";
// Приветственное окно после регистрации — новое (ТЗ 05.12.2026); прежнее
// components/dashboard/WelcomeModal больше не монтируется.
import WelcomeGate from "@/components/onboarding/WelcomeGate";
// import Header from "@/components/Header/Header";

export const metadata: Metadata = {
	title: "EsAI — Все AI в одном месте",
	description: "EsAI — все нейросети в одном месте. ChatGPT, DeepSeek, Claude, Gemini онлайн.",
};

export default function RootLayout({
	children,
}: Readonly<{
	children: React.ReactNode;
}>) {
	return (
		<>
			<WelcomeGate />
			{children}
		</>
	);
}
