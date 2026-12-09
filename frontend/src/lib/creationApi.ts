import axios from 'axios';

export interface Connection {
  id: string;
  revision?: string;
  name: string;
  kind: 'online' | 'local' | 'comfyui';
  protocol: string;
  base_url: string;
  model: string;
  has_key: boolean;
  enabled: boolean;
  network: 'direct' | 'system' | 'proxy';
  proxy_url: string;
  timeout: number;
  text_stream?: boolean;
  modes: string[];
  request_format?: string;
  text_capable?: boolean;
  preset_id?: string;
  context_window?: number | null;
  max_output_tokens?: number | null;
  temperature?: number | null;
  reasoning_effort?: string;
  supports_images?: boolean | null;
  image_protocol?: string | null;
  video_protocol?: string | null;
  model_catalog?: Array<{id: string; name?: string; context_window?: number; max_output_tokens?: number; supports_images?: boolean}>;
  selected_models?: string[];
  is_default?: boolean;
}

export function invalidateCreationMetadata() {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event('creation-metadata-changed'));
  }
}

export function creationError(error: unknown): string {
  if (axios.isAxiosError(error)) {
    const detail = error.response?.data?.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.map(e => e.msg || '设置格式有误').join('；');
    if (!error.response) return '无法连接工作台后端，请检查启动状态；已输入的内容会保留。';
  }
  return '操作未完成，请检查设置后再试。';
}
