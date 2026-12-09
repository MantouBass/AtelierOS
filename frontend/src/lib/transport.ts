// Detect Tauri environment at runtime
export const isTauri = (): boolean => {
    return typeof window !== 'undefined' && '__TAURI__' in window;
};
