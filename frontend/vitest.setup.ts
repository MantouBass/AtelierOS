import '@testing-library/jest-dom/vitest';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach, vi } from 'vitest';
import axios from 'axios';

// These suites are isolated unit/DOM checks. Tests that exercise a transport
// must explicitly replace it with a mock; accidental requests cannot reach a
// running local service or a paid provider.
const blockedRequest = async (): Promise<never> => {
    throw new Error('Network disabled in unit/UI tests; explicitly mock this request');
};
if (axios.defaults) axios.defaults.adapter = blockedRequest;
if (typeof window !== 'undefined' && typeof window.confirm !== 'function') {
    // happy-dom deliberately omits native modal dialogs. Tests must choose the
    // user's answer explicitly by spying on this safe default.
    window.confirm = () => { throw new Error('Explicitly mock window.confirm in this test'); };
}
beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn(blockedRequest));
});

afterEach(() => {
    cleanup();
});
