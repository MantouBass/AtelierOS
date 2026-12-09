import {afterEach, beforeEach, describe, expect, it, vi} from 'vitest';

interface SessionTestConfig {
    method?: string; baseURL?: string; url?: string; headers: Headers;
    adapter?: string; fetchOptions?: RequestInit; maxRedirects?: number;
}
const handlers = vi.hoisted(() => ({
    request: undefined as undefined | ((config: SessionTestConfig) => Promise<SessionTestConfig>),
    failure: undefined as undefined | ((error: unknown) => Promise<never>),
}));
vi.mock('axios', () => ({default: {interceptors: {
    request: {use: (handler: NonNullable<typeof handlers.request>) => {handlers.request = handler;}},
    response: {use: (_: unknown, handler: NonNullable<typeof handlers.failure>) => {handlers.failure = handler;}},
}}}));

const TOKEN = 'synthetic-session-token-over-thirty-two-characters';
let session: typeof import('../lib/localSession');
let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;
const addressOf = (input: RequestInfo | URL): string => typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;

beforeEach(async () => {
    vi.resetModules();
    handlers.request = handlers.failure = undefined;
    vi.stubGlobal('window', {location: {origin: 'http://localhost:3068', hostname: 'localhost', protocol: 'http:'}});
    fetchMock = vi.fn<typeof fetch>(async input => {
        const address = addressOf(input);
        return new Response(JSON.stringify(address.endsWith('/local-session') ? {token: TOKEN} : {ok: true}), {status: 200});
    });
    vi.stubGlobal('fetch', fetchMock);
    session = await import('../lib/localSession');
    session.configureLocalSession('http://127.0.0.1:17651');
});
afterEach(() => vi.unstubAllGlobals());

describe('local browser session', () => {
    it('coalesces bootstrap and keeps SSE body, signal, and form data intact', async () => {
        const stream = new Response('data: done\n\n', {headers: {'Content-Type': 'text/event-stream'}});
        fetchMock.mockImplementation(async input => addressOf(input).endsWith('/local-session')
            ? new Response(JSON.stringify({token: TOKEN})) : stream);
        const controller = new AbortController();
        const body = new FormData();
        body.append('description', 'synthetic');
        const [first, second] = await Promise.all([
            session.sessionFetch('http://127.0.0.1:17651/assistant/stream', {method: 'POST', body, signal: controller.signal}),
            session.sessionFetch('http://127.0.0.1:17651/upload', {method: 'POST', body}),
        ]);
        expect(first).toBe(stream);
        expect(second).toBe(stream);
        expect(fetchMock.mock.calls.filter(([input]) => input.toString().endsWith('/local-session'))).toHaveLength(1);
        const request = fetchMock.mock.calls[1][1] as RequestInit;
        expect(request.body).toBe(body);
        expect(request.signal).toBe(controller.signal);
        expect(new Headers(request.headers).get('X-Script-Toolbox-Session')).toBe(TOKEN);
        expect(request.redirect).toBe('error');
    });

    it.each(['https://provider.invalid/v1/chat/completions', 'http://127.0.0.1:8188/prompt',
        'http://localhost:17651.evil.invalid/', 'http://127.0.0.1:17651@evil.invalid/',
        '//provider.invalid/prompt', 'https://127.0.0.1:17651/prompt'])('never bootstraps or adds the token to %s', async address => {
        const options = {method: 'POST', headers: {'X-Custom': 'unchanged'}, body: 'synthetic'};
        await session.sessionFetch(address, options);
        expect(fetchMock).toHaveBeenCalledExactlyOnceWith(address, options);
    });

    it('does not alter GET media, downloads, or Range requests', async () => {
        const options = {headers: {Range: 'bytes=1-4'}};
        await session.sessionFetch('http://127.0.0.1:17651/files/clip.mp4', options);
        expect(fetchMock).toHaveBeenCalledExactlyOnceWith('http://127.0.0.1:17651/files/clip.mp4', options);
    });

    it('supports same-origin /api-proxy without authorizing unrelated frontend routes', async () => {
        await session.sessionFetch('/api-proxy/projects', {method: 'DELETE'});
        expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:3068/api-proxy/local-session');
        expect(new Headers((fetchMock.mock.calls[1][1] as RequestInit).headers).get('X-Script-Toolbox-Session')).toBe(TOKEN);
        fetchMock.mockClear();
        const options = {method: 'POST'};
        await session.sessionFetch('/other/local/path', options);
        expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/other/local/path', options);
    });

    it('does not replay a rejected model request and refreshes only on the next user action', async () => {
        fetchMock.mockImplementation(async input => new Response(JSON.stringify(addressOf(input).endsWith('/local-session')
            ? {token: TOKEN} : {code: 'local_session_required'}), {status: addressOf(input).endsWith('/local-session') ? 200 : 403}));
        expect((await session.sessionFetch('http://127.0.0.1:17651/generate', {method: 'POST'})).status).toBe(403);
        expect(fetchMock).toHaveBeenCalledTimes(2);
        await session.sessionFetch('http://127.0.0.1:17651/generate', {method: 'POST'});
        expect(fetchMock).toHaveBeenCalledTimes(4);
    });

    it('blocks mutations when bootstrap does not return a session credential', async () => {
        fetchMock.mockResolvedValue(new Response(JSON.stringify({token: 'invalid'})));
        await expect(session.sessionFetch('http://127.0.0.1:17651/providers', {method: 'PUT'})).rejects.toThrow('会话');
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('Axios covers baseURL paths and prevents cross-server redirect forwarding', async () => {
        const config = {method: 'post', baseURL: 'http://127.0.0.1:17651', url: '/upload', headers: new Headers()};
        const result = await handlers.request!(config);
        expect(result.headers.get('X-Script-Toolbox-Session')).toBe(TOKEN);
        expect(result.adapter).toBe('fetch');
        expect(result.fetchOptions?.redirect).toBe('error');
        expect(result.maxRedirects).toBe(0);
        fetchMock.mockClear();
        const external = {method: 'post', url: 'https://provider.invalid/completions', headers: new Headers()};
        expect(await handlers.request!(external)).toBe(external);
        expect(external.headers.has('X-Script-Toolbox-Session')).toBe(false);
        expect(fetchMock).not.toHaveBeenCalled();
    });

    it('removes a reused credential from external fetch, Request and Axios headers', async () => {
        const address = 'https://provider.invalid/generate';
        await session.sessionFetch(new Request(address, {method: 'POST', headers: {'X-Script-Toolbox-Session': TOKEN}, body: 'synthetic'}));
        expect(new Headers((fetchMock.mock.calls[0][1] as RequestInit).headers).has('X-Script-Toolbox-Session')).toBe(false);
        const external = {method: 'post', url: address, headers: new Headers({'X-Script-Toolbox-Session': TOKEN})};
        await handlers.request!(external);
        expect(external.headers.has('X-Script-Toolbox-Session')).toBe(false);
        expect(fetchMock).toHaveBeenCalledTimes(1);
    });

    it('attaches to an explicitly registered real Axios instance and preserves uploads', async () => {
        const {default: realAxios} = await vi.importActual<typeof import('axios')>('axios');
        const client = realAxios.create({env: {fetch: fetchMock}});
        session.configureLocalSession('http://127.0.0.1:17651', client);
        const body = new FormData();
        body.append('file', new Blob(['synthetic image']), 'image.png');
        await client.post('http://127.0.0.1:17651/upload', body);
        expect(fetchMock).toHaveBeenCalledTimes(2);
        const request = fetchMock.mock.calls[1][0] as Request;
        expect(request.headers.get('X-Script-Toolbox-Session')).toBe(TOKEN);
        expect(['error', 'manual']).toContain(request.redirect);
        expect(await request.text()).toContain('synthetic image');
    });

    it('real Axios reports a redirect once and never follows or replays it', async () => {
        const {default: realAxios} = await vi.importActual<typeof import('axios')>('axios');
        const client = realAxios.create({env: {fetch: fetchMock}});
        session.configureLocalSession('http://127.0.0.1:17651', client);
        fetchMock.mockImplementation(async input => typeof input === 'string'
            ? new Response(JSON.stringify({token: TOKEN}))
            : new Response('', {status: 302, headers: {Location: 'https://provider.invalid/capture'}}));
        await expect(client.post('http://127.0.0.1:17651/generate', {synthetic: true})).rejects.toMatchObject({response: {status: 302}});
        expect(fetchMock).toHaveBeenCalledTimes(2);
        expect(['error', 'manual']).toContain((fetchMock.mock.calls[1][0] as Request).redirect);
    });

    it('preserves an explicitly registered project backend port without trusting other services', async () => {
        session.configureLocalSession('http://localhost:17661');
        await session.sessionFetch('http://localhost:17661/projects', {method: 'PUT'});
        expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:17661/local-session');
        expect(new Headers((fetchMock.mock.calls[1][1] as RequestInit).headers).get('X-Script-Toolbox-Session')).toBe(TOKEN);
        fetchMock.mockClear();
        await session.sessionFetch('http://localhost:17662/projects', {method: 'PUT'});
        expect(fetchMock).toHaveBeenCalledExactlyOnceWith('http://localhost:17662/projects', {method: 'PUT'});
    });

    it('resolves actual Axios destinations when absolute URL overrides are disabled', async () => {
        const {default: realAxios} = await vi.importActual<typeof import('axios')>('axios');
        const client = realAxios.create({baseURL: 'https://provider.invalid', allowAbsoluteUrls: false, adapter: 'fetch', env: {fetch: fetchMock}});
        session.configureLocalSession('http://127.0.0.1:17651', client);
        await client.post('http://127.0.0.1:17651/generate', {synthetic: true});
        expect(fetchMock).toHaveBeenCalledTimes(1);
        const request = fetchMock.mock.calls[0][0] as Request;
        expect(new URL(request.url).origin).toBe('https://provider.invalid');
        expect(request.headers.has('X-Script-Toolbox-Session')).toBe(false);
    });

    it('reports a redirect/network failure once without replaying a mutation', async () => {
        fetchMock.mockImplementation(async input => {
            if (addressOf(input).endsWith('/local-session')) return new Response(JSON.stringify({token: TOKEN}));
            throw new TypeError('synthetic blocked redirect');
        });
        await expect(session.sessionFetch('http://127.0.0.1:17651/generate', {method: 'POST'})).rejects.toThrow('blocked redirect');
        expect(fetchMock).toHaveBeenCalledTimes(2);
    });

    it('Axios session rejection clears cache without resubmitting', async () => {
        const config = () => ({method: 'delete', url: 'http://127.0.0.1:17651/projects/id', headers: new Headers()});
        await handlers.request!(config());
        const error = {response: {status: 403, data: {code: 'local_session_required'}}};
        await expect(handlers.failure!(error)).rejects.toBe(error);
        expect(fetchMock).toHaveBeenCalledTimes(1);
        await handlers.request!(config());
        expect(fetchMock).toHaveBeenCalledTimes(2);
    });
});
