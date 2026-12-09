import { describe, expect, it } from 'vitest';

import packageJson from '../../package.json';
import { buildNextDevArgs, buildNextDevEnv } from '../../scripts/run-next-dev.mjs';

describe('frontend dev runtime', () => {
    it('routes npm run dev through the repo-controlled wrapper script', () => {
        expect(packageJson.scripts.dev).toBe('node ./scripts/run-next-dev.mjs');
    });

    it('keeps telemetry disabled and its configuration local to the build', () => {
        const env = buildNextDevEnv({}, 'win32');
        expect(env.NEXT_TELEMETRY_DISABLED).toBe('1');
        expect(env.CI).toBe('1');
    });

    it('enables Watchpack polling by default on macOS', () => {
        const env = buildNextDevEnv({}, 'darwin');

        expect(env.WATCHPACK_POLLING).toBe('true');
        expect(env.WATCHPACK_POLLING_INTERVAL).toBe('1000');
    });

    it('respects explicit watcher overrides from the user environment', () => {
        const env = buildNextDevEnv(
            {
                WATCHPACK_POLLING: 'false',
                WATCHPACK_POLLING_INTERVAL: '250',
            },
            'darwin'
        );

        expect(env.WATCHPACK_POLLING).toBe('false');
        expect(env.WATCHPACK_POLLING_INTERVAL).toBe('250');
    });
    it('defaults to Turbopack without mutating caller arguments', () => {
        const args = ['--hostname', '127.0.0.1'];
        expect(buildNextDevArgs(args, {})).toEqual(['--port', '3068', ...args, '--turbopack']);
        expect(args).toEqual(['--hostname', '127.0.0.1']);
    });

    it('lets the environment opt out of Turbopack', () => {
        expect(buildNextDevArgs([], {SCRIPT_TOOLBOX_DISABLE_TURBOPACK: '1', PORT: '4068'})).toEqual(['--port', '4068']);
    });

    it.each(['--webpack', '--turbo', '--turbopack'])('respects an explicit %s bundler', bundler => {
        expect(buildNextDevArgs([bundler], {})).toEqual(['--port', '3068', bundler]);
    });

    it.each([['--port', '4068'], ['-p', '4068'], ['--port=4068']])('preserves explicit port arguments %j', (...args) => {
        expect(buildNextDevArgs(args, {PORT: '5068'})).toEqual([...args, '--turbopack']);
    });
});
