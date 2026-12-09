import {DEFAULT_SCALE,normalizeScale,type ScalePreferences} from '@/lib/uiScale';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import {
    DEFAULT_THEME,
    SETTINGS_STORE_VERSION,
    THEME_PRESETS,
    resolveThemeForVersion,
    type ThemePreset,
} from '@/lib/themePresets';

export { DEFAULT_THEME, THEME_PRESETS };
export type { ThemePreset };

export type Locale = 'zh' | 'en';

interface SettingsStore {
    uiScale:ScalePreferences;
    setUiScale:(value:ScalePreferences)=>void;
    locale: Locale;
    theme: ThemePreset;
    // 全局动效开关。true = 启用 motion（默认）；false = 降低动效，
    // 由 Providers 挂载 html.no-motion 类来落地（无障碍/性能偏好）。
    animations: boolean;
    setLocale: (locale: Locale) => void;
    setTheme: (theme: ThemePreset) => void;
    setAnimations: (animations: boolean) => void;
}

export const useSettingsStore = create<SettingsStore>()(
    persist(
        (set) => ({
            uiScale:DEFAULT_SCALE,
            setUiScale:value=>set({uiScale:normalizeScale(value)}),
            locale: 'zh',
            theme: DEFAULT_THEME,
            animations: true,
            setLocale: (locale: Locale) => set({ locale }),
            setTheme: (theme: ThemePreset) => set({ theme }),
            setAnimations: (animations: boolean) => set({ animations }),
        }),
        {
            name: 'lumenx-settings',
            version: SETTINGS_STORE_VERSION,
            // Shared first-paint contract: historical atelier default only below v2,
            // studio default only below v3; explicit non-default and v3 choices stay.
            // Other persisted preferences remain untouched by the theme migration.
            migrate: (persisted: unknown, version: number) => {
                const state = (persisted ?? {}) as Partial<SettingsStore>;
                const animations = typeof state.animations === 'boolean' ? state.animations : true;
                const theme = resolveThemeForVersion(state.theme, version);
                return { ...state, theme, animations,uiScale:normalizeScale(state.uiScale) } as SettingsStore;
            },
            // A corrupt or unknown value must not leave the store out of sync
            // with the first-paint script, which already falls back to default.
            merge: (persisted: unknown, current: SettingsStore) => {
                const state = (persisted ?? {}) as Partial<SettingsStore>;
                const theme = THEME_PRESETS.includes(state.theme as ThemePreset)
                    ? (state.theme as ThemePreset)
                    : DEFAULT_THEME;
                const animations = typeof state.animations === 'boolean'
                    ? state.animations
                    : current.animations;
                return { ...current, ...state, theme, animations,uiScale:normalizeScale(state.uiScale) } as SettingsStore;
            },
        }
    )
);
