import { defineConfig } from 'vitest/config';
import path from 'path';
import {fileURLToPath} from 'node:url';

// Virtual, UI-only setup: jsdom has no scrolling layout engine. Do not replace a native method.
const scrollSetup = 'vitest.jsdom-scroll.setup.mjs';
const scrollModule = '\0virtual:' + scrollSetup;

export default defineConfig({
    cacheDir: process.env.SCRIPT_TOOLBOX_VITE_CACHE_DIR,
    esbuild: {
        jsx: 'automatic',
    },
    test: {
        projects: [
            {
                extends: true,
                test: {
                    name: 'unit',
                    environment: 'node',
                    include: ['src/__tests__/**/*.{test,spec}.{ts,tsx}'],
                    setupFiles: ['./vitest.setup.ts'],
                },
            },
            {
                extends: true,
                plugins: [{
                    name: 'jsdom-scroll-setup',
                    resolveId(id) {
                        if (path.basename(id) === scrollSetup) return scrollModule;
                    },
                    load(id) {
                        if (id === scrollModule) return `
                            if (!Element.prototype.scrollIntoView) {
                                Object.defineProperty(Element.prototype, 'scrollIntoView', {
                                    configurable: true, writable: true, value() {},
                                });
                            }
                        `;
                    },
                }],
                test: {
                    name: 'ui',
                    environment: 'jsdom',
                    include: ['src/components/**/*.test.tsx', 'src/components/**/*.spec.tsx'],
                    setupFiles: ['./vitest.setup.ts', './' + scrollSetup],
                },
            },
        ],
    },
    resolve: {
        alias: {
            '@': path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'src'),
        },
    },
});
