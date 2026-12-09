import { defineConfig } from 'vitest/config';
import path from 'path';
import {fileURLToPath} from 'node:url';

export default defineConfig({
    cacheDir: process.env.SCRIPT_TOOLBOX_VITE_CACHE_DIR,
    esbuild: {
        jsx: 'automatic',
    },
    test: {
        environment: 'happy-dom',
        include: [
            'src/components/**/*.test.tsx',
            'src/components/**/*.spec.tsx',
        ],
        setupFiles: ['./vitest.setup.ts'],
    },
    resolve: {
        alias: {
            '@': path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'src'),
        },
    },
});
