import axios from "axios";
import { configureLocalSession } from './localSession';

// Dynamic API URL detection (no port enumeration):
// 1. Explicit override: NEXT_PUBLIC_API_URL (any env / proxy setup).
// 2. Dev mode (`next dev`, NODE_ENV==='development'): backend runs on a separate
//    port, so target the same host on the backend port — works for ANY dev port.
// 3. Production / packaged (Electron): frontend is served by the backend, so use
//    the same origin.
const BACKEND_PORT = process.env.NEXT_PUBLIC_BACKEND_PORT || "17651";

const getApiUrl = (): string => {
    // Explicit override always wins (strip any trailing slash).
    const override = process.env.NEXT_PUBLIC_API_URL;
    if (override && override.trim()) {
        return override.trim().replace(/\/+$/, "");
    }

    if (typeof window !== 'undefined') {
        const { protocol, hostname, port } = window.location;

        // Tauri desktop: frontend served via tauri:// protocol, backend on localhost.
        if (protocol === 'tauri:' || protocol === 'https:' && hostname === 'tauri.localhost') {
            return `http://127.0.0.1:${BACKEND_PORT}`;
        }

        // Dev server: backend lives on a different port regardless of which
        // dev port Next.js picked (3008/3009/3018/...).
        if (process.env.NODE_ENV === 'development') {
            return `${protocol}//${hostname}:${BACKEND_PORT}`;
        }

        // Production / packaged: frontend is served by the backend → same origin.
        return `${protocol}//${hostname}${port ? ':' + port : ''}`;
    }

    // SSR fallback
    return `http://localhost:${BACKEND_PORT}`;
};

export const API_URL = getApiUrl();
configureLocalSession(API_URL);

export const api = {
    /** Lightweight backend liveness probe used by Settings. */
    healthCheck: async (): Promise<{
        ok: boolean;
        time: number;
        log_file: string;
        log_dir: string;
        studio_projects: number;
    }> => {
        const res = await axios.get(`${API_URL}/health`, { timeout: 5000 });
        return res.data;
    },

    /** System dependency report (ffmpeg detection + version) used by
     *  Settings → About. ffmpeg -version can be slightly slow, so a
     *  more generous timeout than healthCheck. */
    checkSystem: async (): Promise<{
        system_info?: Record<string, unknown>;
        dependencies?: {
            ffmpeg?: { available: boolean; message: string; path: string | null };
        };
        status?: string;
    }> => {
        const res = await axios.get(`${API_URL}/system/check`, { timeout: 10000 });
        return res.data;
    },
};
