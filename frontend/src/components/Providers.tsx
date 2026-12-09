"use client";

import UiScaleController from '@/components/shared/UiScaleController';
import { useEffect } from 'react';
import { NextIntlClientProvider } from 'next-intl';
import { useSettingsStore, THEME_PRESETS } from '@/store/settingsStore';
import { getMessages } from '@/lib/i18n';

export function Providers({ children }: { children: React.ReactNode }) {
    const locale = useSettingsStore((s) => s.locale);
    const theme = useSettingsStore((s) => s.theme);
    const animations = useSettingsStore((s) => s.animations);
    const messages = getMessages(locale);

    useEffect(() => {
        const html = document.documentElement;
        // Replace the previous theme classes before applying the current preset.
        html.classList.remove(...THEME_PRESETS, 'dark', 'light');
        html.classList.add(theme);
        if (theme === 'aurora-pulse') void import('@/lib/auroraMotion').then(m => m.initAuroraMotion());
    }, [theme]);

    useEffect(() => {
        // animations=false → 挂 html.no-motion，CSS 据此降低/禁用过渡动画
        document.documentElement.classList.toggle('no-motion', !animations);
    }, [animations]);

    useEffect(() => {
        document.documentElement.lang = locale;
    }, [locale]);

    return (
        <NextIntlClientProvider locale={locale} messages={messages} timeZone="Asia/Shanghai">
            <UiScaleController/>
            {children}
        </NextIntlClientProvider>
    );
}
