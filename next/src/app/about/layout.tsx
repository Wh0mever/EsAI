import type { Metadata } from "next";
import Header from "@/components/main/Header";
import Footer from "@/components/main/Footer";
import { SITE_NAME, SITE_URL } from "@/lib/seo/site";

export const metadata: Metadata = {
	title: `О нас — ${SITE_NAME}`,
	description:
		"EsAI — единая платформа ИИ для работы, творчества и контента: десятки нейросетей (ChatGPT, Claude, Gemini, DeepSeek), Creative Studio с 15 инструментами, Мультстудия и Видеостудия. Единый баланс, без обязательных подписок.",
	alternates: { canonical: `${SITE_URL}/about` },
};

export default function RootLayout({
	children,
}: Readonly<{
	children: React.ReactNode;
}>) {
	return (
		// Страница следует выбранной пользователем теме: цвета внутри — на токенах.
		<div className="min-h-[100dvh] bg-background text-foreground">
			<Header />
			{children}
			<Footer />
		</div>
	);
}
