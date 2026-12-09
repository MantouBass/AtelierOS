import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';

import { assertNoLiveWorkbench, readLiveWorkbenchSession } from '../../scripts/next-build-guard.mjs';

describe('next build guard', () => {
    const projectRoot = 'C:/workspace/AtelierOS';
    const temporaryDirectories: string[] = [];

    afterEach(() => {
        for (const directory of temporaryDirectories.splice(0)) {
            rmSync(directory, { recursive: true, force: true });
        }
    });

    function sessionFile(record: unknown) {
        const directory = mkdtempSync(path.join(tmpdir(), 'script-toolbox-build-guard-'));
        temporaryDirectories.push(directory);
        const file = path.join(directory, 'workbench-session.json');
        writeFileSync(file, JSON.stringify(record));
        return file;
    }

    it('ignores a checkout without a workbench session', () => {
        const file = path.join(tmpdir(), `missing-${Date.now()}-${Math.random()}.json`);
        expect(readLiveWorkbenchSession({ sessionFile: file, projectRoot })).toBeNull();
        expect(() => assertNoLiveWorkbench({ sessionFile: file, projectRoot })).not.toThrow();
    });

    it('ignores sessions whose supervisor already exited', () => {
        const file = sessionFile({ pid: 4321, projectRoot, frontendPort: 3068 });
        expect(readLiveWorkbenchSession({ sessionFile: file, projectRoot, isAlive: () => false })).toBeNull();
    });

    it('ignores live sessions from another checkout', () => {
        const file = sessionFile({ pid: 4321, projectRoot: 'C:/workspace/OtherWorkbench', frontendPort: 3068 });
        expect(readLiveWorkbenchSession({ sessionFile: file, projectRoot, isAlive: () => true })).toBeNull();
    });

    it('ignores malformed session files', () => {
        const directory = mkdtempSync(path.join(tmpdir(), 'script-toolbox-build-guard-'));
        temporaryDirectories.push(directory);
        const file = path.join(directory, 'workbench-session.json');
        writeFileSync(file, '{"pid": "4321"');
        expect(readLiveWorkbenchSession({ sessionFile: file, projectRoot, isAlive: () => true })).toBeNull();
    });

    it('detects a live session for this checkout', () => {
        const file = sessionFile({ pid: 4321, projectRoot, frontendPort: 3068 });
        expect(readLiveWorkbenchSession({ sessionFile: file, projectRoot, isAlive: () => true })).toMatchObject({
            pid: 4321,
            frontendPort: 3068,
        });
    });

    it('refuses a non-isolated build while the app is running', () => {
        const file = sessionFile({ pid: 4321, projectRoot, frontendPort: 3068 });
        expect(() => assertNoLiveWorkbench({ sessionFile: file, projectRoot, isAlive: () => true })).toThrow(
            /running on port 3068.*SCRIPT_TOOLBOX_NEXT_DIST_DIR/s,
        );
    });
});
