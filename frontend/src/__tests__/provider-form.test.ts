import {describe, expect, it} from 'vitest';
import {providerForm} from '@/lib/providerApi';
import type {Connection} from '@/lib/creationApi';

describe('new local workflow service form', () => {
  it('saves a new ComfyUI service using its own protocol without a text model', () => {
    const form = providerForm(undefined, 'comfyui');
    expect(form.kind).toBe('comfyui');
    expect(form.request_format).toBe('comfyui');
    expect(form.model).toBe('');
    expect(form.api_key).toBe('');
    expect(form.expected_revision).toBeNull();
  });
  it('retains the accepted provider revision and explicit optional nulls in an edit', () => {
    const form=providerForm({id:'fixture',revision:'accepted-r2',kind:'online',protocol:'openai_chat',max_output_tokens:null,context_window:null} as Connection);
    expect(form.expected_revision).toBe('accepted-r2');
    expect(form.max_output_tokens).toBeNull();
    expect(form.context_window).toBeNull();
    expect(form.api_key).toBe('');
  });
});
