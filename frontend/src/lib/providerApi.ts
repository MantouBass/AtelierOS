import {invalidateCreationMetadata} from './creationApi';
import axios from 'axios';
import {API_URL} from './api';
import type {Connection} from './creationApi';

export interface ModelInfo {id: string; name?: string; context_window?: number; max_output_tokens?: number; supports_images?: boolean}
export interface NetworkSettings {direct: boolean; revision: string; mode: 'direct' | 'system'}
export interface ProviderPreset {id: string; name: string; abbr: string; base_url: string; request_format: string; model: string; kind: 'online' | 'local'; key_required: boolean; key_url: string; hint: string}
export interface ProviderForm {
  expected_revision: string | null;
  id: string; preset_id: string; name: string; kind: 'online' | 'local' | 'comfyui'; base_url: string; api_key: string; request_format: string; model: string;
  context_window: number | null; max_output_tokens: number | null; temperature: number | null; reasoning_effort: string; supports_images: boolean | null;
  enabled: boolean; clear_key: boolean; network: 'direct' | 'system' | 'proxy'; proxy_url: string; timeout: number; text_stream?: boolean;
  image_protocol: string | null; video_protocol: string | null; model_catalog: ModelInfo[]; selected_models: string[];
}
export function providerForm(row?: Connection, kind: ProviderForm['kind'] = 'online'): ProviderForm {
  return {expected_revision: row?.revision || null, id: row?.id || '', preset_id: row?.preset_id || '', name: row?.name || '', kind: row?.kind || kind, base_url: row?.base_url || '', api_key: '', request_format: (row?.kind || kind) === 'comfyui' ? 'comfyui' : row?.request_format || ((row?.kind || kind) === 'local' ? 'ollama' : 'openai_chat'), model: row?.model || '', context_window: row?.context_window || null, max_output_tokens: row?.max_output_tokens || null, temperature: row?.temperature ?? null, reasoning_effort: row?.reasoning_effort || 'auto', supports_images: row?.supports_images ?? null, enabled: row?.enabled ?? true, clear_key: false, network: row?.network || 'direct', proxy_url: row?.proxy_url || '', timeout: row?.timeout || 900, text_stream: row?.text_stream ?? true, image_protocol: row?.image_protocol || null, video_protocol: row?.video_protocol || null, model_catalog: row?.model_catalog || [], selected_models: row?.selected_models || []};
}
const root = API_URL + '/providers';
function providerUpdated<T>(result: T): T {
  invalidateCreationMetadata();
  if (typeof window !== 'undefined') window.dispatchEvent(new Event('script-toolbox-text-api-updated'));
  return result;
}
export const providerApi = {
  network: () => axios.get<NetworkSettings>(root + '/network').then(r => r.data),
  saveNetwork: (settings: Pick<NetworkSettings, 'direct' | 'revision'>) => axios.put<NetworkSettings>(root + '/network', settings).then(r => {
    if (typeof window !== 'undefined') window.dispatchEvent(new Event('script-toolbox-network-updated'));
    return r.data;
  }),
  list: () => axios.get<Connection[]>(root).then(r => r.data),
  options: () => axios.get<{presets: ProviderPreset[]}>(root + '/options').then(r => r.data),
  openPreset: (id: string) => axios.post(root + '/presets/' + id + '/open'),
  save: (form: ProviderForm) => axios.post<Connection>(root, form).then(r => providerUpdated(r.data)),
  models: (form: ProviderForm) => axios.post<{models: ModelInfo[]; message: string}>(root + '/models', form).then(r => r.data),
  test: (form: ProviderForm) => axios.post<{ok: boolean; response?: string; message?: string; supports_images?: boolean; capability_source?: string; capability_confirmed?: boolean; proxy_state?: {note?: string}}>(root + '/test', form).then(r => r.data),
  remove: (id: string, revision?: string) => axios.delete(root + '/' + id, {params:{expected_revision:revision}}).then(providerUpdated),
  reveal: (id: string, revision?: string | null) => axios.post<{api_key: string}>(root + '/' + id + '/secret', null, {params:{expected_revision:revision}}).then(r => r.data.api_key),
};
