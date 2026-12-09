// @vitest-environment happy-dom
// 本套件验证 localStorage 持久化、一次迁移与首屏脚本对 documentElement 的写入，
// 需要 DOM；其余 Node 测试仍使用默认 node 环境。
import { describe, it, expect, beforeEach } from 'vitest';
import { useSettingsStore, THEME_PRESETS, DEFAULT_THEME } from '@/store/settingsStore';
import { resolveThemeForVersion, THEME_FIRST_PAINT_SCRIPT } from '@/lib/themePresets';

const STORAGE_KEY = 'lumenx-settings';

interface StoredSettings {
    state?: { theme?: unknown; animations?: boolean };
    version?: number;
}

function seed(stored: StoredSettings) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
}

function runFirstPaint(): string {
    document.documentElement.className = '';
    new Function(THEME_FIRST_PAINT_SCRIPT)();
    return document.documentElement.className;
}

describe('settingsStore', () => {
    beforeEach(() => {
        localStorage.clear();
        document.documentElement.className = '';
        useSettingsStore.setState({ locale: 'zh', theme: DEFAULT_THEME, animations: true });
    });

    it('has correct default values', () => {
        const state = useSettingsStore.getState();
        expect(state.locale).toBe('zh');
        expect(state.theme).toBe('aurora-pulse');
    });

    it('setLocale updates locale', () => {
        useSettingsStore.getState().setLocale('en');
        expect(useSettingsStore.getState().locale).toBe('en');
    });

    it('setTheme updates theme', () => {
        useSettingsStore.getState().setTheme('atelier-light');
        expect(useSettingsStore.getState().theme).toBe('atelier-light');
    });

    it('setLocale rejects invalid values at type level', () => {
        // Verify type constraint works - both valid locales are accepted
        useSettingsStore.getState().setLocale('zh');
        expect(useSettingsStore.getState().locale).toBe('zh');
        useSettingsStore.getState().setLocale('en');
        expect(useSettingsStore.getState().locale).toBe('en');
    });

    it('setTheme accepts every theme preset', () => {
        // All presets must be settable (guards against enum drift)
        for (const preset of THEME_PRESETS) {
            useSettingsStore.getState().setTheme(preset);
            expect(useSettingsStore.getState().theme).toBe(preset);
        }
    });

    it('exposes five presets with aurora-pulse as default', () => {
        expect(THEME_PRESETS).toEqual([
            'deep-violet',
            'studio-dark',
            'atelier-dark',
            'atelier-light',
            'aurora-pulse',
        ]);
        expect(DEFAULT_THEME).toBe('aurora-pulse');
    });

    it('migrates the v1 default atelier-dark through historical defaults and keeps motion preference', async () => {
        seed({ state: { theme: 'atelier-dark', animations: false }, version: 1 });

        await useSettingsStore.persist.rehydrate();

        expect(useSettingsStore.getState().theme).toBe(DEFAULT_THEME);
        expect(useSettingsStore.getState().animations).toBe(false);
    });

    it('keeps other explicitly chosen v1 themes during migration', async () => {
        seed({ state: { theme: 'atelier-light' }, version: 1 });

        await useSettingsStore.persist.rehydrate();

        expect(useSettingsStore.getState().theme).toBe('atelier-light');
    });

    it.each([
        ['bridge-dark', 1],
        ['brand-light', 2],
    ] as const)('migrates the removed %s theme from v%i to the default', async (theme, version) => {
        useSettingsStore.getState().setTheme('atelier-light');
        seed({ state: { theme }, version });

        await useSettingsStore.persist.rehydrate();

        expect(useSettingsStore.getState().theme).toBe(DEFAULT_THEME);
    });

    it('does not force-change atelier-dark after the user reselects it at v2', async () => {
        seed({ state: { theme: 'atelier-dark' }, version: 2 });

        await useSettingsStore.persist.rehydrate();

        expect(useSettingsStore.getState().theme).toBe('atelier-dark');
    });

    it('falls back to the default for unknown or pre-v1 themes', async () => {
        seed({ state: { theme: 'dark' }, version: 0 });

        await useSettingsStore.persist.rehydrate();

        expect(useSettingsStore.getState().theme).toBe(DEFAULT_THEME);
    });

    it('falls back for an unknown current-version theme without touching explicit presets', async () => {
        seed({ state: { theme: 'sepia' }, version: 5 });
        await useSettingsStore.persist.rehydrate();
        expect(useSettingsStore.getState().theme).toBe(DEFAULT_THEME);

        seed({ state: { theme: 'atelier-light' }, version: 5 });
        await useSettingsStore.persist.rehydrate();
        expect(useSettingsStore.getState().theme).toBe('atelier-light');
    });

    it('first paint follows the same rules as the store migration', () => {
        const cases: { stored: StoredSettings; expected: string }[] = [
            { stored: { state: { theme: 'atelier-light' }, version: 0 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'atelier-dark' }, version: 1 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'bridge-dark' }, version: 1 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'atelier-dark' }, version: 2 }, expected: 'atelier-dark' },
            { stored: { state: { theme: 'studio-dark' }, version: 2 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'unknown' }, version: 3 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'atelier-light' }, version: 3 }, expected: 'atelier-light' },
            { stored: { state: { theme: 'studio-dark' }, version: 3 }, expected: 'studio-dark' },
            { stored: { state: { theme: 'deep-violet' }, version: 4 }, expected: DEFAULT_THEME },
            { stored: { state: { theme: 'deep-violet' }, version: 5 }, expected: 'deep-violet' },
            { stored: {}, expected: DEFAULT_THEME },
        ];

        for (const { stored, expected } of cases) {
            seed(stored);
            expect(runFirstPaint()).toBe(expected);
            expect(resolveThemeForVersion(stored.state?.theme, stored.version ?? 0)).toBe(expected);
        }
    });
});
