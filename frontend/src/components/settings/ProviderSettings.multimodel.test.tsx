import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {beforeEach, expect, it, vi} from 'vitest';
import type {Connection} from '@/lib/creationApi';
import PluginBindingsDrawer from '@/components/modules/studio-plugins/PluginBindingsDrawer';
import {studioApi, type ConnectionOption, type Plugin} from '@/components/modules/studio-plugins/studioPluginApi';
import DocumentWorkbenchSurface from '@/components/studio-surfaces/DocumentWorkbenchSurface';

const m = vi.hoisted(() => ({
  list: vi.fn(),
  options: vi.fn(),
  models: vi.fn(),
  test: vi.fn(),
  save: vi.fn(),
  reveal: vi.fn(),
  remove: vi.fn(),
}));
vi.mock('@/lib/providerApi', async original => ({
  ...await original<typeof import('@/lib/providerApi')>(),
  providerApi: m,
}));
vi.mock('./GlobalNetworkSettings', () => ({default: () => null, NetworkPolicySummary: () => null}));
vi.mock('@/components/shared/ModelSelect', () => ({
  default: (props: import('react').ComponentProps<typeof import('@/components/shared/ModelSelect').default>) => (
    <select aria-label={props.ariaLabel} value={props.value} onChange={event => props.onChange(event.target.value)}>
      {props.options.map(option => {
        const value = typeof option === 'object' ? option.value : option;
        const label = typeof option === 'object' ? option.label : option;
        return <option key={value} value={value}>{label}</option>;
      })}
    </select>
  ),
}));
import ProviderSettings from './ProviderSettings';

const multiRow: Connection = {
  id: 'relay-1',
  revision: 'rev-1',
  name: '统一中转 API',
  kind: 'online',
  protocol: 'openai_chat',
  base_url: 'https://relay.example.test/v1',
  model: 'claude-sonnet-4',
  has_key: true,
  enabled: true,
  network: 'direct',
  proxy_url: '',
  timeout: 900,
  modes: [],
  model_catalog: [
    {id: 'claude-sonnet-4', name: 'Claude Sonnet 4'},
    {id: 'gpt-6.2-sol', name: 'GPT-6.2 Sol'},
    {id: 'deepseek-v3', name: 'DeepSeek V3'},
  ],
  selected_models: ['claude-sonnet-4'],
};

beforeEach(() => {
  vi.resetAllMocks();
  window.location.hash = '#/settings/providers';
  m.list.mockResolvedValue([multiRow]);
  m.options.mockResolvedValue({presets: []});
  m.save.mockResolvedValue({...multiRow, revision: 'rev-2'});
});

it('selects multiple models and adds custom models under a single API provider', async () => {
  render(<ProviderSettings/>);
  fireEvent.click(await screen.findByRole('button', {name: '编辑 统一中转 API'}));

  const gptCheckbox = screen.getByLabelText(/GPT-6\.2 Sol/);
  fireEvent.click(gptCheckbox);

  fireEvent.change(screen.getByLabelText('添加其他模型名称'), {target: {value: 'gemini-2.5-pro, qwen3-max'}});
  fireEvent.click(screen.getByRole('button', {name: '添加模型'}));

  fireEvent.click(screen.getByText('保存设置'));
  await waitFor(() => expect(m.save).toHaveBeenCalledWith(expect.objectContaining({
    model: 'claude-sonnet-4',
    selected_models: ['claude-sonnet-4', 'gpt-6.2-sol', 'gemini-2.5-pro', 'qwen3-max'],
  })));
});

it('binds different models from the same API to director and executor roles', async () => {
  const bindingsSpy = vi.spyOn(studioApi, 'bindings').mockImplementation(async (_id, next) => ({
    ...plugin,
    bindings: next,
  }));
  const plugin: Plugin = {
    source_type: 'local',
    plugin_dir: '/plugins/demo',
    bindings: {
      director_connection_id: 'relay-1',
      director_model: '',
      executor_connection_id: 'relay-1',
      executor_model: '',
      compute_connection_id: '',
      comfy_root_override: '',
      workspace_dir_override: '',
    },
    manifest: {
      id: 'demo',
      name: '影视工坊',
      version: '1.0.0',
      layout_mode: 'pipeline',
      surfaces: [],
      stages: [],
      model_roles: [
        {id: 'director', label: '导演模型'},
        {id: 'executor', label: '执行模型'},
      ],
      compute_profiles: [],
    },
  };
  const connections: ConnectionOption[] = [{
    id: 'relay-1',
    name: '统一中转 API',
    model: 'claude-sonnet-4',
    selected_models: ['claude-sonnet-4', 'gpt-6.2-sol', 'deepseek-v3'],
    kind: 'online',
    enabled: true,
    text_capable: true,
  }];
  const onSaved = vi.fn();

  render(<PluginBindingsDrawer plugin={plugin} connections={connections} onClose={vi.fn()} onSaved={onSaved}/>);
  fireEvent.change(screen.getByLabelText('导演模型使用模型'), {target: {value: 'gpt-6.2-sol'}});
  fireEvent.change(screen.getByLabelText('执行模型使用模型'), {target: {value: 'deepseek-v3'}});
  fireEvent.click(screen.getByRole('button', {name: '保存绑定'}));

  await waitFor(() => expect(bindingsSpy).toHaveBeenCalledWith('demo', expect.objectContaining({
    director_connection_id: 'relay-1',
    director_model: 'gpt-6.2-sol',
    executor_connection_id: 'relay-1',
    executor_model: 'deepseek-v3',
  })));
  expect(onSaved).toHaveBeenCalledTimes(1);
});

it('switches models live inside DocumentWorkbenchSurface and forwards model override', async () => {
  const onAssist = vi.fn().mockResolvedValue('已切换模型回复');
  render(<DocumentWorkbenchSurface
    model={{documents: [{id: '01_screenplay.md', title: '剧本', preview: '初稿'}]}}
    drafts={{}}
    onDraftChange={vi.fn()}
    manifestVersion={1}
    onSave={vi.fn()}
    role="director"
    assistModels={['claude-sonnet-4', 'gpt-6.2-sol', 'deepseek-v3']}
    defaultAssistModel="claude-sonnet-4"
    onAssist={onAssist}
  />);

  fireEvent.change(screen.getByLabelText('协助模型'), {target: {value: 'gpt-6.2-sol'}});
  fireEvent.change(screen.getByPlaceholderText(/输入创意想法或修改要求/), {target: {value: '帮我润色第一幕'}});
  fireEvent.click(screen.getByRole('button', {name: /发送给导演/}));

  await waitFor(() => expect(onAssist).toHaveBeenCalledWith(
    '帮我润色第一幕',
    expect.objectContaining({model: 'gpt-6.2-sol'}),
  ));
});
