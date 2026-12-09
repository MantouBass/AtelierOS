import "./globals.css";
import "./ui-scale.css";
import {SCALE_FIRST_PAINT_SCRIPT} from "@/lib/uiScale";
import { Providers } from "@/components/Providers";
import TauriDragBar from "@/components/layout/TauriDragBar";
import { DEFAULT_THEME, THEME_FIRST_PAINT_SCRIPT } from "@/lib/themePresets";
import AppDataBoundary from '@/components/AppDataBoundary';

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh" className={DEFAULT_THEME} suppressHydrationWarning>
      <head>
        <title>AtelierOS · 工坊台</title>
        <meta name="description" content="AtelierOS 本地 AI 创作工坊、资产库与导演工作台" />
        <script
          dangerouslySetInnerHTML={{
            __html: THEME_FIRST_PAINT_SCRIPT,
          }}
        />
        <script dangerouslySetInnerHTML={{__html:SCALE_FIRST_PAINT_SCRIPT}}/>
      </head>
      <body className="font-sans bg-background text-foreground antialiased">
        <Providers>
          <AppDataBoundary><TauriDragBar />{children}</AppDataBoundary>
        </Providers>
      </body>
    </html>
  );
}
