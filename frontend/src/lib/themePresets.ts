/**
 * Theme tokens, persistence migration and first paint share this contract.
 * Pure module: safe to import from RootLayout.
 */
export type ThemePreset =
    | 'deep-violet'
    | 'studio-dark'
    | 'atelier-dark'
    | 'atelier-light'
    | 'aurora-pulse';

export const THEME_PRESETS: ThemePreset[] = [
    'deep-violet',
    'studio-dark',
    'atelier-dark',
    'atelier-light',
    'aurora-pulse',
];

export const DEFAULT_THEME: ThemePreset = 'aurora-pulse';
export const SETTINGS_STORE_VERSION = 5;

/** Only migrate a historical default before its replacement version. */
export function resolveThemeForVersion(theme: unknown, version: number): ThemePreset {
    if (version < 1 || !THEME_PRESETS.includes(theme as ThemePreset)) {
        return DEFAULT_THEME;
    }
    if ((version < 2 && theme === 'atelier-dark') ||
        (version < 3 && theme === 'studio-dark') ||
        (version < 5 && theme === 'deep-violet')) {
        return DEFAULT_THEME;
    }
    return theme as ThemePreset;
}

/** No persistence writes; remove theme classes only, preserving motion/scale. */
export const THEME_FIRST_PAINT_SCRIPT = `(function(){var P=${JSON.stringify(THEME_PRESETS)},D=${JSON.stringify(DEFAULT_THEME)};function apply(t){var e=document.documentElement;P.forEach(function(p){e.classList.remove(p);});e.classList.add(t);}try{var d=JSON.parse(localStorage.getItem("lumenx-settings")||"{}");var t=d.state&&d.state.theme;var v=typeof d.version==="number"?d.version:0;if(v<1||P.indexOf(t)<0||(v<2&&t==="atelier-dark")||(v<3&&t==="studio-dark")||(v<5&&t==="deep-violet")){t=D;}apply(t);}catch(e){apply(D);}})();`;
