import axios, {type AxiosInstance} from 'axios';

const HEADER = 'X-Script-Toolbox-Session';
const SAFE = new Set(['GET', 'HEAD', 'OPTIONS']);
const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]']);
const tokens = new Map<string, string>();
const pending = new Map<string, Promise<string>>();
const bases = new Set<string>();
const installed = new WeakSet<AxiosInstance>();

function baseFor(value: string): string | undefined {
  try {
    const current = typeof window === 'undefined' ? 'http://127.0.0.1:17651' : window.location.origin;
    const url = new URL(value, current);
    if (url.protocol !== 'http:' || !LOCAL_HOSTS.has(url.hostname) || url.username || url.password || url.search || url.hash) return undefined;
    return url.origin + url.pathname.replace(/\/+$/, '');
  } catch { return undefined; }
}

function targetFor(value: string): string | undefined {
  try {
    const current = typeof window === 'undefined' ? 'http://127.0.0.1:17651' : window.location.origin;
    const target = new URL(value, current);
    if (target.protocol !== 'http:' || !LOCAL_HOSTS.has(target.hostname) || target.username || target.password) return undefined;
    for (const base of Array.from(bases)) {
      const root = new URL(base);
      if (target.origin === root.origin && (!root.pathname.replace(/\/$/, '') || target.pathname === root.pathname || target.pathname.startsWith(root.pathname.replace(/\/$/, '') + '/'))) return base;
    }
  } catch { /* An invalid or external address never receives the local credential. */ }
  return undefined;
}

async function tokenFor(base: string): Promise<string> {
  const known = tokens.get(base);
  if (known) return known;
  const active = pending.get(base);
  if (active) return active;
  const operation = (async () => {
    const response = await globalThis.fetch(base + '/local-session', {cache: 'no-store', redirect: 'error', signal: AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error('无法建立本机会话，请重新打开 Script Toolbox 后刷新页面');
    const row: unknown = await response.json();
    const token = row && typeof row === 'object' && 'token' in row ? row.token : undefined;
    if (typeof token !== 'string' || token.length < 32 || token.length > 256) throw new Error('后台会话版本不一致，请关闭并重新打开 Script Toolbox');
    tokens.set(base, token);
    return token;
  })();
  pending.set(base, operation);
  try { return await operation; } finally { pending.delete(base); }
}

export function configureLocalSession(apiUrl: string, client: AxiosInstance = axios): void {
  const base = baseFor(apiUrl);
  if (base) bases.add(base);
  if (typeof window !== 'undefined' && LOCAL_HOSTS.has(window.location.hostname) && window.location.protocol === 'http:') bases.add(window.location.origin + '/api-proxy');
  if (installed.has(client) || !client.interceptors?.request?.use) return;
  installed.add(client);
  client.interceptors.request.use(async config => {
    // Never let a default/reused credential escape through another API client.
    config.headers.delete(HEADER);
    const value = config.url || '';
    const address = typeof client.getUri === 'function' ? client.getUri(config)
      : config.baseURL && (config.allowAbsoluteUrls === false || !/^(?:[a-z][a-z\d+.-]*:|\/\/)/i.test(value))
        ? config.baseURL.replace(/\/+$/, '') + '/' + value.replace(/^\/+/, '') : value;
    const target = targetFor(address);
    if (target && !SAFE.has((config.method || 'GET').toUpperCase())) {
      config.headers.set(HEADER, await tokenFor(target));
      // A local redirect must not forward this credential to another server.
      config.adapter = 'fetch';
      config.fetchOptions = {...config.fetchOptions, redirect: 'error'};
      config.maxRedirects = 0;
    }
    return config;
  });
  client.interceptors.response.use(undefined, error => {
    if (error?.response?.status === 403 && error.response.data?.code === 'local_session_required') tokens.clear();
    return Promise.reject(error);
  });
}

export async function sessionFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const value = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
  const base = targetFor(value);
  const method = (init?.method || (typeof input === 'object' && 'method' in input ? input.method : 'GET')).toUpperCase();
  const headers = new Headers(init?.headers || (typeof input === 'object' && 'headers' in input ? input.headers : undefined));
  if (!base || SAFE.has(method)) {
    if (!headers.has(HEADER)) return globalThis.fetch(input, init);
    headers.delete(HEADER);
    return globalThis.fetch(input, {...init, headers});
  }
  headers.set(HEADER, await tokenFor(base));
  // Never replay a model request. A stale session is reported to the user.
  const response = await globalThis.fetch(input, {...init, headers, redirect: 'error'});
  if (response.status === 403) tokens.delete(base);
  return response;
}
