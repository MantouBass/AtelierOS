import {useState, type ComponentProps} from 'react';
import {act, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {expect, it, vi} from 'vitest';
import ArtifactShelfDrawer from './ArtifactShelfDrawer';
import AudioDeckSurface from './AudioDeckSurface';
import DocumentWorkbenchSurface, {mergeOrGuardProjectJson, unwrapFence} from './DocumentWorkbenchSurface';
import ImageGallerySurface, {ActionButtons} from './ImageGallerySurface';
import {audioDeck} from '../modules/studio-plugins/studioPluginApi';
import LiveProgressSurface from './LiveProgressSurface';
import ParameterFormSurface from './ParameterFormSurface';
import PreflightPanel from './PreflightPanel';
import StageStepper from './StageStepper';
import VideoReviewSurface from './VideoReviewSurface';
import WorkbenchAssistDrawer from './WorkbenchAssistDrawer';
import type {ParameterField, ParsedStudioAttachmentResult, ProgressEvent, StudioStage, Values} from './types';

const stages: StudioStage[] = [
  {id: 'review', title: '审片', order: 2, stage_group: 'execution', surfaces: ['video_review']},
  {id: 'draft', title: '剧本', order: 1, stage_group: 'creative', approval_required: true, surfaces: ['document_workbench']},
];
const editable = {id: 'save_document', label: '保存文档'};

function ControlledDocumentWorkbench({manifestVersion = 0, ...props}:
  Omit<ComponentProps<typeof DocumentWorkbenchSurface>, 'drafts' | 'onDraftChange' | 'manifestVersion'> & {manifestVersion?: number}) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  return <DocumentWorkbenchSurface {...props} manifestVersion={manifestVersion} drafts={drafts} onDraftChange={(id, value, expected) => {
    setDrafts(previous => {
      if (expected !== undefined && previous[id] !== expected) return previous;
      const next = {...previous};
      if (value === undefined) delete next[id];
      else next[id] = value;
      return next;
    });
  }}/>;
}

function editDocument(title: string) {
  fireEvent.click(screen.getByRole('button', {name: '源码编辑'}));
  return screen.getByRole('textbox', {name: title});
}

it('orders pipeline gates, shows state, and hides the entire stepper in workbench mode', () => {
  const choose = vi.fn();
  const props = {stages, activeStage: 'draft', statuses: {draft: 'completed'}, onSelect: choose};
  const view = render(<StageStepper layoutMode="pipeline" {...props}/>);
  const gates = within(screen.getByRole('navigation', {name: '工坊阶段'})).getAllByRole('button');
  expect(gates[0]).toHaveTextContent('已完成');
  expect(gates[0]).toHaveAttribute('aria-current', 'step');
  fireEvent.click(gates[1]);
  expect(choose).toHaveBeenCalledWith('review');
  view.rerender(<StageStepper layoutMode="workbench" {...props}/>);
  expect(screen.queryByRole('navigation', {name: '工坊阶段'})).toBeNull();
});

it('uses field declarations to reveal controls and emits one artifact picker request', () => {
  const pick = vi.fn();
  const fields: ParameterField[] = [
    {id: 'advanced', type: 'toggle', label: '高级参数'},
    {id: 'size', type: 'slider', label: '尺寸', min: 1, max: 4, visible_when: {advanced: true}},
    {id: 'audio', type: 'artifact_picker', label: '配乐', kind: 'audio', visible_when: {advanced: true}},
  ];
  function Example() {
    const [values, setValues] = useState<Values>({});
    return <ParameterFormSurface fields={fields} values={values} onPick={pick} onChange={(id, value) => setValues({...values, [id]: value})}/>;
  }
  render(<Example/>);
  expect(screen.queryByLabelText('尺寸')).toBeNull();
  fireEvent.click(screen.getByLabelText('高级参数'));
  expect(screen.getByRole('slider', {name: '尺寸'})).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '配乐'}));
  expect(pick).toHaveBeenCalledExactlyOnceWith(fields[2]);
});

it('supports array visible_when conditions so engine-specific controls swap cleanly', () => {
  const fields: ParameterField[] = [
    {id: 'image_backend', type: 'segmented', label: '生图引擎', options: [
      {value: 'moss', label: 'MOSS'}, {value: 'krea2', label: 'Krea2'}, {value: 'qwen21', label: 'Qwen2.1'},
    ]},
    {id: 'krea2_mode', type: 'segmented', label: 'Krea 2 清晰度模式', visible_when: {image_backend: 'krea2'}, options: [
      {value: 'two_pass', label: '默认二采'}, {value: 'usd_upscale', label: '二采 + USD 放大'},
    ]},
    {id: 'image_res', type: 'segmented', label: '定妆图分辨率', visible_when: {image_backend: ['moss', 'qwen21']}, options: [
      {value: '1080p', label: '1080p'}, {value: '2k', label: '2K'},
    ]},
  ];
  function Example() {
    const [values, setValues] = useState<Values>({image_backend: 'moss', krea2_mode: 'two_pass', image_res: '1080p'});
    return <ParameterFormSurface fields={fields} values={values} onChange={(id, value) => setValues({...values, [id]: value})}/>;
  }
  render(<Example/>);
  expect(screen.getByRole('group', {name: '定妆图分辨率'})).toBeVisible();
  expect(screen.queryByRole('group', {name: 'Krea 2 清晰度模式'})).toBeNull();
  const mossBtn = screen.getByRole('button', {name: 'MOSS'});
  const kreaBtn = screen.getByRole('button', {name: 'Krea2'});
  expect(mossBtn).toHaveAttribute('aria-pressed', 'true');
  expect(mossBtn).toHaveClass('px-btn-gold', 'is-active');
  expect(kreaBtn).toHaveAttribute('aria-pressed', 'false');
  expect(kreaBtn).not.toHaveClass('px-btn-gold');
  fireEvent.click(kreaBtn);
  expect(kreaBtn).toHaveAttribute('aria-pressed', 'true');
  expect(kreaBtn).toHaveClass('px-btn-gold', 'is-active');
  expect(mossBtn).toHaveAttribute('aria-pressed', 'false');
  expect(screen.getByRole('group', {name: 'Krea 2 清晰度模式'})).toBeVisible();
  expect(screen.queryByRole('group', {name: '定妆图分辨率'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: 'Qwen2.1'}));
  expect(screen.getByRole('group', {name: '定妆图分辨率'})).toBeVisible();
  expect(screen.queryByRole('group', {name: 'Krea 2 清晰度模式'})).toBeNull();
});

it('bounds each rounded recommendation card and exposes the full truncated model and LoRA names', () => {
  const items = ['MOSS', 'Krea2', 'Qwen2.1'].map(engine => ({
    engine, label: engine, style: engine + '-base', style_label: engine + '-cinematic-long-model-name',
    lora_label: engine + '-cinematic-long-lora-name',
  }));
  render(<ParameterFormSurface fields={[{id: 'notes', type: 'text', label: '备注'}]} values={{}} onChange={vi.fn()}
    recommendation={{recommended_backend: 'MOSS', items}} onSelectRecommendation={vi.fn()}/>);
  const panel = screen.getByLabelText('AI 推荐生图方案');
  expect(panel).toHaveClass('rounded-xl', 'overflow-hidden');
  for (const item of items) {
    const card = within(panel).getByRole('button', {name: new RegExp(item.style_label)});
    expect(card).toHaveClass('rounded-xl', 'w-full', 'min-w-0', 'overflow-hidden');
    for (const text of [`主模型：${item.style_label}`, `LoRA：${item.lora_label}`]) {
      const line = within(card).getByText(text);
      expect(line).toHaveClass('block', 'w-full', 'max-w-full', 'truncate');
      expect(line).toHaveAttribute('title', text);
    }
  }
});

it('separates multiline engine cards from compact resolution tabs and bounds the select', () => {
  const fields: ParameterField[] = [
    {id: 'image_backend', label: '生图引擎', type: 'card_select', options: [
      {value: 'moss', label: 'MOSS', description: '适合电影风格'}, {value: 'krea2', label: 'Krea2'},
    ]},
    {id: 'image_res', label: '分辨率', type: 'segmented', options: [{value: '2k', label: '2K'}]},
    {id: 'style', label: 'MOSS 主模型风格', type: 'select', options: [{value: 'film', label: '长模型名称'}]},
  ];
  const change = vi.fn();
  render(<ParameterFormSurface compact embedded fields={fields} values={{image_backend: 'moss', image_res: '2k'}} onChange={change}/>);
  const group = screen.getByRole('group', {name: '生图引擎'});
  expect(group).toHaveClass('grid', 'grid-cols-1', 'sm:grid-cols-3');
  expect(group.parentElement).toHaveClass('sm:col-span-2', 'xl:col-span-3');
  for (const card of within(group).getAllByRole('button')) {
    expect(card).toHaveClass('flex-col', 'rounded-xl', 'whitespace-normal');
    expect(card).not.toHaveClass('px-tab');
  }
  expect(within(group).getByText('适合电影风格')).toHaveClass('block', 'leading-snug');
  expect(within(group).getByRole('button', {name: /MOSS/})).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(within(group).getByRole('button', {name: 'Krea2'}));
  expect(change).toHaveBeenCalledWith('image_backend', 'krea2');
  expect(within(screen.getByRole('group', {name: '分辨率'})).getByRole('button', {name: '2K'})).toHaveClass('px-tab');
  expect(screen.getByRole('combobox', {name: 'MOSS 主模型风格'})).toHaveClass('w-full', 'min-w-0', 'max-w-full');
});

it('places a toggle beside its label and description in the same row', () => {
  const change = vi.fn();
  render(<ParameterFormSurface fields={[{id: 'toggle', type: 'toggle', label: '启用配置', description: '应用到当前阶段'}]}
    values={{toggle: false}} onChange={change}/>);
  const toggle = screen.getByRole('checkbox', {name: '启用配置'});
  const row = toggle.closest('label');
  expect(row).toHaveClass('flex', 'items-center', 'justify-between', 'bg-surface-inset');
  expect(row?.firstElementChild).toHaveTextContent('启用配置应用到当前阶段');
  expect(toggle).toHaveClass('peer');
  expect(toggle.nextElementSibling).toHaveAttribute('aria-hidden', 'true');
  expect(toggle.nextElementSibling).toHaveClass('rounded-full', 'peer-checked:bg-primary');
  expect(toggle).toHaveAccessibleDescription('应用到当前阶段');
  fireEvent.click(toggle);
  expect(change).toHaveBeenCalledExactlyOnceWith('toggle', true);
});

it('marks only danger buttons with the failure token and dispatches the original card action', () => {
  const onAction = vi.fn();
  const remove = {id: 'delete_asset', label: '删除封面', variant: 'danger' as const, params: {asset_id: 'cover'}};
  render(<ActionButtons actions={[{id: 'preview', label: '预览'}, remove]} onAction={onAction}/>);
  const button = screen.getByRole('button', {name: remove.label});
  expect(button).toHaveClass('text-status-failed-fg');
  expect(button.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  expect(screen.getByRole('button', {name: '预览'})).not.toHaveClass('text-status-failed-fg');
  fireEvent.click(button);
  expect(onAction).toHaveBeenCalledExactlyOnceWith(remove);
});

it('routes media card actions with their declared parameters', () => {
  const callback = vi.fn();
  const image = {id: 'paint', label: '局部修图', params: {only: 'image1'}};
  const audio = {id: 'pick', label: '选用试音', params: {take: 'A'}};
  const video = {id: 'redo', label: '重渲此镜', params: {only: 'shot1'}};
  render(<>
    <ImageGallerySurface items={[{id: 'a', title: '图像', actions: [image]}]} onAction={callback}/>
    <AudioDeckSurface model={{auditions: [{id: 'audition', title: '声音', takes: [{id: 'a', title: '试音 A', actions: [audio]}]}], tracks: []}} onAction={callback}/>
    <VideoReviewSurface model={{clips: [{id: 'a', title: '镜头', actions: [video]}]}} onAction={callback}/>
  </>);
  for (const action of [image, audio, video]) fireEvent.click(screen.getByRole('button', {name: action.label}));
  expect(callback.mock.calls).toEqual([[image], [audio], [video]]);
});

it('keeps every badge, compares via the overlay, and preserves full action names in compact cards', () => {
  const redraw = {id: 'generate_image', label: '使用这张图片的参数重绘同款', params: {seed: 12345}};
  const remove = {id: 'delete_asset', label: '删除当前图片', variant: 'danger' as const};
  const badges = ['seed 1234567890123456789', '1088×1920', '9:16'];
  const onAction = vi.fn();
  render(<ImageGallerySurface items={[
    {id: 'a', title: '样图 A', url: '/a.png', badges, actions: [redraw, remove]},
    {id: 'b', title: '样图 B', url: '/b.png'},
  ]} onAction={onAction}/>);
  const [first, second] = screen.getAllByRole('article').map(card => within(card));
  expect(first.getByText(badges.join(' · '))).toBeVisible();
  const zoom = first.getByRole('button', {name: '放大 样图 A'});
  const checkbox = first.getByRole('checkbox', {name: '对比'});
  expect(zoom).not.toContainElement(checkbox);
  fireEvent.click(first.getByText('对比'));
  expect(checkbox).toBeChecked();
  expect(screen.queryByRole('dialog')).toBeNull();
  fireEvent.click(second.getByText('对比'));
  expect(screen.getByRole('button', {name: '对比所选'})).toBeEnabled();
  expect(screen.queryByRole('dialog')).toBeNull();

  const compactRedraw = first.getByRole('button', {name: redraw.label});
  const compactRemove = first.getByRole('button', {name: remove.label});
  expect(compactRedraw).toHaveTextContent('重绘同款');
  expect(compactRedraw).toHaveAttribute('title', redraw.label);
  expect(compactRemove).toHaveAttribute('title', remove.label);
  expect(compactRemove.textContent).toBe('');
  expect(compactRemove.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
  fireEvent.click(compactRedraw);
  fireEvent.click(compactRemove);
  expect(onAction.mock.calls).toEqual([[redraw], [remove]]);

  fireEvent.click(zoom);
  const preview = within(screen.getByRole('dialog', {name: '图片预览'}));
  expect(preview.getByRole('button', {name: redraw.label})).toHaveTextContent(redraw.label);
  expect(preview.getByRole('button', {name: remove.label})).toHaveTextContent(remove.label);
});

it('counts gallery groups and offers the full prompt and item actions in the image lightbox', () => {
  const action = {id: 'refine', label: '调整这张图', params: {item: 'hero'}};
  const onAction = vi.fn();
  const prompt = '完整画面提示词：' + '环境与镜头细节'.repeat(28);
  render(<ImageGallerySurface items={[
    {id: 'hero', title: '人物锚点', url: '/hero.png', group: '定妆', prompt, description: '另有简短描述', actions: [action]},
    {id: 'coat', title: '外套替换图', url: '/coat.png', group: '定妆'},
    {id: 'river', title: '河岸', url: '/river.png', group: '场景'},
    {id: 'other', title: '未分组素材', url: '/other.png'},
  ]} onAction={onAction}/>);
  const gallery = within(screen.getByRole('region', {name: '图片画廊'}));
  expect(gallery.getByRole('button', {name: '全部 (4)'})).toHaveAttribute('aria-pressed', 'true');
  expect(gallery.getByRole('button', {name: '场景 (1)'})).toBeVisible();
  const group = gallery.getByRole('button', {name: '定妆 (2)'});
  fireEvent.click(group);
  expect(group).toHaveAttribute('aria-pressed', 'true');
  expect(gallery.queryByRole('heading', {name: '河岸'})).toBeNull();
  expect(gallery.queryByRole('heading', {name: '未分组素材'})).toBeNull();
  const open = gallery.getByRole('button', {name: '放大 人物锚点'});
  expect(within(open).getByRole('img', {name: '人物锚点'})).toHaveClass('object-contain');
  fireEvent.click(open);
  const lightbox = within(screen.getByRole('dialog', {name: '图片预览'}));
  expect(lightbox.getByText('完整提示词').closest('details')).toHaveAttribute('open');
  expect(lightbox.getByText(prompt)).toBeVisible();
  fireEvent.click(lightbox.getByRole('button', {name: action.label}));
  expect(onAction).toHaveBeenCalledExactlyOnceWith(action);
  expect(screen.queryByRole('dialog', {name: '图片预览'})).toBeNull();
  expect(open).toHaveFocus();
  fireEvent.click(open);
  fireEvent.click(within(screen.getByRole('dialog', {name: '图片预览'})).getByRole('button', {name: '关闭预览'}));
  expect(screen.queryByRole('dialog', {name: '图片预览'})).toBeNull();
});

it('marks the selected audio take and gives each quality metric a separate chip', () => {
  render(<AudioDeckSurface model={{auditions: [{
    id: 'audition', title: '合成试音组', image: '/character.png', takes: [{
      id: 'take', title: '乙版', selected: true, duration: 4.5, badges: ['F0 192 Hz', '亮度 0.73', '响度 -16 LUFS'],
    }, {id: 'alternate', title: '甲版'}],
  }], tracks: []}} onAction={vi.fn()}/>);
  const group = within(screen.getByRole('region', {name: '合成试音组'}));
  expect(group.getByRole('img', {name: '合成试音组'})).toBeVisible();
  const [selected, other] = group.getAllByRole('article');
  expect(selected).toHaveClass('border-primary', 'bg-gradient-to-b');
  expect(within(selected).getByText(/已选定主轨/)).toBeVisible();
  expect(within(other).queryByText(/已选定主轨/)).toBeNull();
  const metrics = within(within(selected).getByRole('list', {name: '音频质检指标'}));
  expect(metrics.getAllByRole('listitem').map(badge => badge.textContent)).toEqual(
    expect.arrayContaining(['时长 4.50 秒', 'F0 192 Hz', '亮度 0.73', '响度 -16 LUFS']),
  );
});

it('uses Gate 3 headings and switches between lyrics and the selected ABC score without losing the score text', async () => {
  const lyrics = '[Chorus]\r\n雨后的街灯\r\n';
  const first = 'X:1\nT:夜雨\nM:4/4\nQ:1/4=88\nK:C\nCDEF |';
  const second = 'X:2\nT:天晴\nK:G\nGABc |';
  const model = audioDeck({
    auditions_heading: '① 候选音乐', auditions_count_label: '候选', tracks_heading: '② 入选音乐', tracks_count_label: '入选',
    auditions: [{id: 'pool', takes: [{id: 'a'}, {id: 'b'}]}], tracks: [{id: 'master'}],
    sheet_panel: {title: '夜行', style: '城市民谣', lyrics, scores: [
      {id: 'one', label: 'Seed 1', content: first}, {id: 'two', label: 'Seed 2', content: second},
    ]},
  });
  const writeText = vi.fn().mockResolvedValue(undefined);
  const original = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText}});
  try {
    render(<AudioDeckSurface model={model} onAction={vi.fn()}/>);
    const deck = within(screen.getByRole('region', {name: '音频试听'}));
    expect(deck.getByRole('heading', {name: '① 候选音乐'})).toBeVisible();
    expect(deck.getByText('候选 2 轨')).toBeVisible();
    expect(deck.getByRole('heading', {name: '② 入选音乐'})).toBeVisible();
    expect(deck.getByText('入选 1 条')).toBeVisible();
    const region = screen.getByRole('region', {name: '歌词与曲谱'});
    const sheet = within(region);
    expect(sheet.getByRole('heading', {name: '歌词与曲谱 · 夜行'})).toBeVisible();
    expect(sheet.getByRole('button', {name: '当前歌词'})).toHaveAttribute('aria-pressed', 'true');
    expect(sheet.getByText('曲风：城市民谣')).toBeVisible();
    expect(sheet.getByText('[Chorus]')).toHaveClass('font-semibold', 'text-primary');
    expect(sheet.getByText('雨后的街灯')).toBeVisible();
    fireEvent.click(sheet.getByRole('button', {name: '复制当前内容'}));
    expect(await sheet.findByRole('button', {name: '已复制'})).toBeVisible();
    expect(writeText).toHaveBeenLastCalledWith(lyrics);

    fireEvent.click(sheet.getByRole('button', {name: 'ABC 曲谱 (2)'}));
    expect(sheet.queryByText('[Chorus]')).toBeNull();
    expect(sheet.getByRole('button', {name: 'Seed 1'})).toHaveAttribute('aria-pressed', 'true');
    const badges = () => within(sheet.getByRole('list', {name: 'ABC 元数据'})).getAllByRole('listitem').map(li => li.textContent);
    expect(badges()).toEqual(['T: 夜雨', 'M: 4/4', 'Q: 1/4=88', 'K: C']);
    expect(region.querySelector('pre')?.textContent).toBe(first);
    fireEvent.click(sheet.getByRole('button', {name: 'Seed 2'}));
    expect(sheet.getByRole('button', {name: 'Seed 2'})).toHaveAttribute('aria-pressed', 'true');
    expect(badges()).toEqual(['T: 天晴', 'K: G']);
    expect(region.querySelector('pre')?.textContent).toBe(second);
    fireEvent.click(sheet.getByRole('button', {name: '复制当前内容'}));
    expect(await sheet.findByRole('button', {name: '已复制'})).toBeVisible();
    expect(writeText).toHaveBeenLastCalledWith(second);
  } finally {
    if (original) Object.defineProperty(navigator, 'clipboard', original);
    else Reflect.deleteProperty(navigator, 'clipboard');
  }
});

it('omits an undeclared sheet and explains empty lyrics and ABC scores without enabling copy', () => {
  const onAction = vi.fn();
  const view = render(<AudioDeckSurface model={audioDeck({sheet_panel: {}})} onAction={onAction}/>);
  expect(screen.queryByRole('region', {name: '歌词与曲谱'})).toBeNull();
  view.rerender(<AudioDeckSurface model={audioDeck({sheet_panel: {scores: []}})} onAction={onAction}/>);
  const sheet = within(screen.getByRole('region', {name: '歌词与曲谱'}));
  expect(sheet.getByText('暂无歌词')).toBeVisible();
  expect(sheet.getByRole('button', {name: '复制当前内容'})).toBeDisabled();
  fireEvent.click(sheet.getByRole('button', {name: 'ABC 曲谱 (0)'}));
  expect(sheet.getByText('暂无 ABC 曲谱（可在第一步点「仅生成可编辑 ABC 乐谱」，或生成音乐后自动查看）')).toBeVisible();
  expect(sheet.queryByRole('group', {name: '选择曲谱'})).toBeNull();
  expect(sheet.getByRole('button', {name: '复制当前内容'})).toBeDisabled();
});

it('uses the real audio clock for the waveform, playback, pause and seeking', async () => {
  render(<AudioDeckSurface model={{auditions: [], tracks: [
    {id: 'a', title: '试听样本', url: '/a.wav', duration: 100, waveform: [0.15, 0.8, 0.4]},
  ]}} onAction={vi.fn()}/>);
  const media = screen.getByLabelText('试听样本', {selector: 'audio'}) as HTMLAudioElement;
  expect(media.controls).toBe(false);
  Object.defineProperty(media, 'duration', {value: 120, configurable: true});
  fireEvent.loadedMetadata(media);
  expect(screen.getByText('00:00 / 02:00')).toBeVisible();
  const waveform = within(screen.getByRole('group', {name: '音频波形'}));
  expect(waveform.getAllByRole('button')).toHaveLength(36);
  fireEvent.click(waveform.getByRole('button', {name: '跳转到第 18 段'}));
  expect(media.currentTime).toBe(60);
  expect(screen.getByText('01:00 / 02:00')).toBeVisible();
  const play = vi.spyOn(media, 'play').mockResolvedValue(undefined);
  const pause = vi.spyOn(media, 'pause').mockImplementation(() => {});
  fireEvent.click(screen.getByRole('button', {name: '播放 试听样本'}));
  expect(play).toHaveBeenCalledOnce();
  Object.defineProperty(media, 'paused', {value: false, configurable: true});
  fireEvent.play(media);
  fireEvent.click(screen.getByRole('button', {name: '暂停 试听样本'}));
  expect(pause).toHaveBeenCalledOnce();
  fireEvent.pause(media);
  expect(screen.getByRole('button', {name: '播放 试听样本'})).toBeVisible();
});

it('puts delivery ahead of shot cards and preserves visible status and tail-frame previews', () => {
  render(<VideoReviewSurface model={{
    master: {id: 'master', title: '合成成片', url: '/master.mp4'},
    clips: [{id: 'shot', title: '合成镜头', url: '/shot.mp4', status: '审核通过', tailFrame: '/tail.png'}],
  }} onAction={vi.fn()}/>);
  const review = within(screen.getByRole('region', {name: '视频审片'}));
  const [master, shot] = review.getAllByRole('article');
  expect(within(master).getByText('成片交付')).toBeVisible();
  expect(within(master).getByRole('heading', {name: '合成成片'})).toBeVisible();
  expect(within(shot).getByText('审核通过')).toBeVisible();
  const thumbnails = within(within(shot).getByRole('list', {name: '尾帧缩略条'}));
  expect(thumbnails.getByRole('img', {name: '合成镜头 尾帧'})).toBeVisible();
});

it('filters the asset shelf by declared media kind and returns the source identity', () => {
  const select = vi.fn();
  const identity = {id: 's', plugin_id: 'sound', plugin_name: '声音', project_id: 'demo', url: '/files/demo'};
  render(<ArtifactShelfDrawer open kind="audio" items={[
    {...identity, kind: 'image', title: '封面'}, {...identity, kind: 'audio', title: '母带'},
  ]} onClose={vi.fn()} onSelect={select}/>);
  expect(screen.queryByText('封面')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '选用此素材'}));
  expect(select).toHaveBeenCalledWith(expect.objectContaining({plugin_id: 'sound', title: '母带', kind: 'audio'}));
});

it('renders progress and requires a manual callback for cancellation and process control', () => {
  const cancel = vi.fn();
  const control = vi.fn();
  render(<>
    <LiveProgressSurface active events={[{event: 'progress', percent: 42, message: '正在生成'}]} onCancel={cancel}/>
    <PreflightPanel model={{status: 'warn', comfy_online: true, checks: [{id: 'model', label: '权重', status: 'warn', fix_hint: '选择模型'}]}}
      onControl={control}/>
  </>);
  expect(screen.getByRole('progressbar')).toHaveValue(42);
  expect(cancel).not.toHaveBeenCalled();
  expect(control).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: '取消适配器任务'}));
  fireEvent.click(screen.getByRole('button', {name: '手动停止本机 ComfyUI'}));
  expect(cancel).toHaveBeenCalledOnce();
  expect(control).toHaveBeenCalledWith('stop_comfyui');
});

it('offers manual ComfyUI recovery only for inactive offline failures with a start action', () => {
  const start = vi.fn();
  const log: ProgressEvent = {event: 'log', text: '[ERROR] ComfyUI is not running at http://localhost:8188.'};
  const result: ProgressEvent = {event: 'result', ok: false};
  const offline = [log, result];
  const button = {name: '启动本机 ComfyUI'};
  const {rerender} = render(<LiveProgressSurface active={false} events={offline} onStartComfy={start}/>);
  expect(start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', button));
  expect(start).toHaveBeenCalledOnce();

  rerender(<LiveProgressSurface active events={offline} onStartComfy={start}/>);
  expect(screen.queryByRole('button', button)).toBeNull();
  rerender(<LiveProgressSurface active={false} events={[{event: 'log', text: '[ERROR] 缺少参考音频'}, result]} onStartComfy={start}/>);
  expect(screen.queryByRole('button', button)).toBeNull();
  rerender(<LiveProgressSurface active={false} events={[log]} onStartComfy={start}/>);
  expect(screen.queryByRole('button', button)).toBeNull();
  rerender(<LiveProgressSurface active={false} events={offline}/>);
  expect(screen.queryByRole('button', button)).toBeNull();
});

it('hides idle progress and expands failed logs with at most four distinct errors', () => {
  const view = render(<LiveProgressSurface active={false} events={[]}/>);
  expect(screen.queryByRole('region', {name: '任务进度'})).toBeNull();
  const errors = [
    '[ERROR] 缺少角色图', 'X 场景未设置', 'ERROR: 文件不存在', 'Blocked by validation', '[ERROR] 额外问题',
  ];
  const log = {event: 'log' as const, text: ['正在检查', errors[0], ...errors].join('\r\n')};
  view.rerender(<LiveProgressSurface active events={[log]}/>);
  expect(screen.getByText('任务日志').closest('details')).not.toHaveAttribute('open');
  expect(screen.queryByRole('list', {name: '任务错误摘要'})).toBeNull();
  view.rerender(<LiveProgressSurface active={false} events={[log, {event: 'result', ok: false, summary: '任务失败'}]}/>);
  const summary = screen.getByRole('list', {name: '任务错误摘要'});
  expect(summary).toHaveClass('text-status-failed-fg');
  expect(within(summary).getAllByRole('listitem').map(item => item.textContent)).toEqual(errors.slice(0, 4));
  const details = screen.getByText('任务日志').closest('details');
  expect(details).toHaveAttribute('open');
  expect(details).toHaveTextContent('额外问题');
});

it('collapses completed progress details by default and supports expand and dismiss', () => {
  const dismiss = vi.fn();
  const events: ProgressEvent[] = [
    {event: 'artifact', kind: 'image', path: '/synthetic.png', item_id: '合成任务产物'},
    {event: 'log', text: '合成任务日志'}, {event: 'result', ok: true, summary: '出图完成'},
  ];
  render(<LiveProgressSurface active={false} events={events} onDismiss={dismiss}/>);
  const region = screen.getByRole('region', {name: '任务进度'});
  expect(region).toHaveClass('shrink-0');
  expect(screen.getByText('出图完成')).toBeVisible();
  expect(screen.getByRole('progressbar')).toHaveValue(100);
  expect(screen.getByRole('button', {name: '展开详情'})).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByRole('img')).toBeNull();
  expect(screen.queryByText('任务日志')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '展开详情'}));
  expect(screen.getByRole('button', {name: '收起详情'})).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('img', {name: '合成任务产物'})).toBeVisible();
  expect(screen.getByText('合成任务日志')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '收起详情'}));
  expect(screen.queryByText('任务日志')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '关闭任务进度'}));
  expect(dismiss).toHaveBeenCalledOnce();
});

it('resets manually collapsed progress details for the next active run and preserves failed error summaries', () => {
  const log: ProgressEvent = {event: 'log', text: '[ERROR] 合成故障'};
  const {rerender} = render(<LiveProgressSurface active={false} events={[log, {event: 'result', ok: false}]} onDismiss={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button', {name: '收起详情'}));
  expect(screen.getByRole('list', {name: '任务错误摘要'})).toHaveTextContent('[ERROR] 合成故障');
  expect(screen.queryByText('任务日志')).toBeNull();
  rerender(<LiveProgressSurface active events={[{event: 'log', text: '新任务日志'}]} onDismiss={vi.fn()}/>);
  expect(screen.getByRole('button', {name: '收起详情'})).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText('任务日志')).toBeInTheDocument();
  expect(screen.queryByRole('button', {name: '关闭任务进度'})).toBeNull();
});

it('offers workbench text targets, switches models, sends attachments and conversation context, and applies cleaned text to the selected field', async () => {
  const fields: ParameterField[] = [
    {id: 'title', label: '标题', type: 'text'}, {id: 'prompt', label: '正向词', type: 'textarea'},
    {id: 'negative', label: '负向词', type: 'textarea'},
    {id: 'hidden', label: '隐藏词', type: 'textarea', visible_when: {advanced: true}},
    {id: 'aspect', label: '画幅', type: 'select'},
  ];
  const apply = vi.fn();
  const assist = vi.fn().mockResolvedValueOnce(' ```text\n a detailed castle \n``` ').mockResolvedValueOnce('英文提示词');
  const parsed: ParsedStudioAttachmentResult = {attachments: [
    {name: 'reference.png', kind: 'image', content: '', media_type: 'image/png', data: 'synthetic-image-data',
      width: 1, height: 1, char_count: 0, original_chars: 0, truncated: false, size_bytes: 3},
    {name: 'notes.md', kind: 'text', content: '合成参考说明', media_type: 'text/plain', data: '',
      width: 0, height: 0, char_count: 6, original_chars: 6, truncated: false, size_bytes: 18},
  ], skipped: []};
  const parse = vi.fn().mockResolvedValue(parsed);
  render(<WorkbenchAssistDrawer open onClose={vi.fn()} pluginName="合成工作流" fields={fields}
    values={{prompt: '城堡', negative: '模糊', aspect: '16:9', hidden: '不应发送'}} onApplyField={apply}
    assistModels={['base', 'vision']} defaultAssistModel="base" onAssist={assist} onParseAttachments={parse} onOpenBindings={vi.fn()}/>);
  expect(assist).not.toHaveBeenCalled();
  const targets = screen.getByRole('combobox', {name: '目标参数框'});
  expect(targets).toHaveValue('prompt');
  expect(within(targets).getAllByRole('option').map(item => item.textContent)).toEqual(['标题', '正向词', '负向词']);
  fireEvent.change(screen.getByRole('combobox', {name: '助手模型'}), {target: {value: 'vision'}});
  const files = [new File(['img'], 'reference.png', {type: 'image/png'}), new File(['文档'], 'notes.md', {type: 'text/plain'})];
  fireEvent.change(screen.getByLabelText('添加助手附件'), {target: {files}});
  await waitFor(() => expect(parse).toHaveBeenCalledExactlyOnceWith(files));
  expect(await screen.findByText('参考图：reference.png')).toBeVisible();
  const input = screen.getByRole('textbox', {name: '助手请求'});
  fireEvent.change(input, {target: {value: '按参考图扩写'}});
  fireEvent.keyDown(input, {key: 'Enter'});
  expect(assist).not.toHaveBeenCalled();
  fireEvent.keyDown(input, {key: 'Enter', ctrlKey: true});
  await waitFor(() => expect(assist).toHaveBeenCalledExactlyOnceWith('按参考图扩写', {
    document_id: 'prompt',
    document_content: '当前目标字段：正向词\n当前内容：城堡\n当前已选工作台参数：{"prompt":"城堡","negative":"模糊","aspect":"16:9"}',
    model: 'vision', attachments: parsed.attachments.map(({name, kind, content, media_type, data, truncated}) =>
      ({name, kind, content, media_type, data, truncated})),
  }));
  const log = screen.getByRole('log', {name: 'AI 助手对话'});
  expect(await within(log).findByText('a detailed castle')).toBeVisible();
  fireEvent.click(within(log).getByRole('button', {name: '填入参数框'}));
  expect(apply).toHaveBeenLastCalledWith('prompt', 'a detailed castle', false);
  fireEvent.change(targets, {target: {value: 'negative'}});
  fireEvent.click(within(log).getByRole('button', {name: '追加到参数框'}));
  expect(apply).toHaveBeenLastCalledWith('negative', 'a detailed castle', true);
  fireEvent.change(input, {target: {value: '继续调整负向词'}});
  fireEvent.keyDown(input, {key: 'Enter', metaKey: true});
  await waitFor(() => expect(assist).toHaveBeenCalledTimes(2));
  expect(assist.mock.calls[1][0]).toContain('按参考图扩写');
  expect(assist.mock.calls[1][0]).toContain('a detailed castle');
  expect(assist.mock.calls[1][0]).toContain('继续调整负向词');
  expect(assist.mock.calls[1][1].document_id).toBe('negative');
  expect(assist.mock.calls[1][1].attachments).toBeUndefined();
  expect(await within(log).findByText('英文提示词')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '清空记录'}));
  expect(within(log).queryByText('a detailed castle')).toBeNull();
  expect(apply).toHaveBeenCalledTimes(2);
});

it('retains workbench assistant drafts and attachments after provider failure and prevents duplicate sends', async () => {
  let reject!: (reason: Error) => void;
  const assist = vi.fn(() => new Promise<string>((_, fail) => { reject = fail; }));
  const parse = vi.fn().mockResolvedValue({attachments: [{name: 'ref.md', kind: 'text', content: '参考', media_type: 'text/plain',
    data: '', width: 0, height: 0, char_count: 2, original_chars: 2, truncated: false, size_bytes: 6}], skipped: []});
  render(<WorkbenchAssistDrawer open onClose={vi.fn()} pluginName="合成" fields={[{id: 'prompt', label: '提示词', type: 'textarea'}]}
    values={{prompt: '原词'}} onApplyField={vi.fn()} onAssist={assist} onParseAttachments={parse} onOpenBindings={vi.fn()}/>);
  fireEvent.change(screen.getByLabelText('添加助手附件'), {target: {files: [new File(['参考'], 'ref.md')]}});
  await screen.findByText('文档：ref.md');
  const input = screen.getByRole('textbox', {name: '助手请求'});
  fireEvent.change(input, {target: {value: '保留请求草稿'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给 AI 助手'}));
  fireEvent.keyDown(input, {key: 'Enter', ctrlKey: true});
  expect(assist).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', {name: '发送给 AI 助手'})).toBeDisabled();
  await act(async () => reject(new Error('合成供应商失败')));
  expect(screen.getByRole('alert')).toHaveTextContent('合成供应商失败');
  expect(input).toHaveValue('保留请求草稿');
  expect(screen.getByText('文档：ref.md')).toBeVisible();
  expect(screen.getByRole('button', {name: '发送给 AI 助手'})).toBeEnabled();
});

it('opens documents in reading mode, formats Markdown and lets users toggle the same source', () => {
  const body = '# **序章**\n\n开始\n\n## 人物登场\n\n- 带上地图\n- 准备灯具\n\n> 保留原声\n\n### 完成\n\n**加粗段落**与`take_id`。';
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'script.md', title: '剧本', body, saveAction: editable}]}}
    onSave={vi.fn()}/>);
  const reader = screen.getByRole('button', {name: '阅览视图'});
  const source = screen.getByRole('button', {name: '源码编辑'});
  expect(reader).toHaveAttribute('aria-pressed', 'true');
  expect(source).toHaveAttribute('aria-pressed', 'false');
  expect(screen.queryByRole('textbox', {name: '剧本'})).toBeNull();
  for (const title of ['序章', '人物登场', '完成']) expect(screen.getByRole('heading', {name: title})).toBeVisible();
  expect(screen.getByText('开始', {selector: 'p'})).toBeVisible();
  expect(screen.getByText('带上地图', {selector: 'li'})).toBeVisible();
  expect(screen.getByText('准备灯具', {selector: 'li'})).toBeVisible();
  expect(screen.getByText('保留原声').closest('blockquote')).toBeInTheDocument();
  expect(screen.getByText('加粗段落', {selector: 'strong'})).toBeVisible();
  expect(screen.getByText('take_id', {selector: 'code'})).toBeVisible();
  expect(screen.getByRole('list', {name: '文档元信息'})).toHaveTextContent('script.md');
  expect(editDocument('剧本')).toHaveValue(body);
  expect(source).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(reader);
  expect(screen.queryByRole('textbox', {name: '剧本'})).toBeNull();
  expect(screen.getByRole('heading', {name: '序章'})).toBeVisible();
  fireEvent.click(source);
  expect(screen.getByRole('textbox', {name: '剧本'})).toHaveValue(body);
});

it('summarizes JSON configuration by value, nested key, and list size and preserves invalid JSON as text', () => {
  const body = JSON.stringify({style: '纪录片', lyrics: '纸山'.repeat(180), cover_art: {prompt: '远山剪影'},
    sequences: [{id: 'scene-1'}, {id: 'scene-2'}]});
  const broken = '{"unfinished":';
  render(<ControlledDocumentWorkbench model={{documents: [
    {id: 'scene.json', title: '场景配置', body, saveAction: editable},
    {id: 'broken.json', title: '未完成配置', body: broken, saveAction: editable},
  ]}} onSave={vi.fn()}/>);
  const summary = within(screen.getByRole('region', {name: '关键配置摘要'}));
  expect(summary.getByText('style')).toBeVisible();
  expect(summary.getByText('style').closest('dl')).toHaveClass('sm:grid-cols-2');
  expect(summary.getByText('style').parentElement).toHaveClass('sm:col-span-2');
  expect(summary.getByText('纪录片')).toBeVisible();
  expect(summary.getByText('lyrics')).toBeVisible();
  expect(summary.queryByText('纸山'.repeat(180))).toBeNull();
  expect(summary.getByText('cover_art.prompt')).toBeVisible();
  expect(summary.getByText('远山剪影')).toBeVisible();
  expect(summary.getByText('sequences')).toBeVisible();
  expect(summary.getByText('2 项')).toBeVisible();
  expect(editDocument('场景配置')).toHaveValue(body);
  fireEvent.click(screen.getByRole('button', {name: '阅览视图'}));
  fireEvent.click(screen.getByRole('button', {name: '未完成配置'}));
  expect(screen.queryByRole('region', {name: '关键配置摘要'})).toBeNull();
  expect(screen.getByText(broken)).toBeVisible();
});

it('requests AI only from the explicit assist control', async () => {
  const assist = vi.fn().mockResolvedValue('草稿建议');
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'a', title: '草稿', body: '写好的文本'}]}}
    role="director" onSave={vi.fn()} onAssist={assist}/>);
  expect(assist).not.toHaveBeenCalled();
  expect(screen.getByText('导演协助')).toBeVisible();
  expect(screen.getByText('当前目标文档：草稿')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '根据当前内容润色/补全'}));
  const input = screen.getByLabelText('协助请求');
  expect((input as HTMLTextAreaElement).value).toMatch(/润色|补全/);
  expect(assist).not.toHaveBeenCalled();
  fireEvent.change(input, {target: {value: '润色对白'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  expect(await screen.findByText('草稿建议')).toBeVisible();
  expect(assist).toHaveBeenCalledExactlyOnceWith('润色对白', {
    document_id: 'a', document_content: '写好的文本', diagnostics: [],
  });
});

it('keeps a long Markdown reply inside the top half of the fixed discussion pane', async () => {
  const reply = '### 策划方案\n- **明确镜头**\n- 使用 `take_id`\n\n' + '长回复。'.repeat(2500);
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'plan.md', title: '策划', body: '原文', saveAction: editable}]}}
    role="director" onSave={vi.fn()} onAssist={vi.fn().mockResolvedValue(reply)}/>);
  const surface = screen.getByRole('region', {name: '文档工作台'});
  const editor = screen.getByRole('region', {name: '文档创作'});
  const assistant = screen.getByRole('complementary', {name: 'AI 协助'});
  const log = within(assistant).getByRole('log');
  const input = within(assistant).getByRole('textbox', {name: '协助请求'});
  const send = within(assistant).getByRole('button', {name: '发送给导演'});
  const composer = input.closest('form');

  expect(surface).toHaveClass('xl:min-h-[480px]', 'xl:h-[clamp(480px,calc(100dvh-215px),840px)]', 'xl:overflow-hidden');
  expect(editor).toHaveClass('h-full', 'min-h-0', 'overflow-hidden');
  expect(assistant).toHaveClass('h-full', 'min-h-0', 'overflow-hidden');
  expect(log.parentElement).toBe(composer?.parentElement);
  expect(log.parentElement).toHaveClass('flex', 'min-h-0', 'flex-1', 'flex-col', 'overflow-hidden');
  expect(log.parentElement).not.toHaveClass('grid');
  expect(log).toHaveClass('min-h-0', 'flex-1', 'overflow-y-auto');
  expect(composer).toHaveClass('flex', 'min-h-min', 'max-h-[52%]', 'shrink-0', 'flex-col');
  expect(input).toHaveClass('min-h-[60px]', 'max-h-[140px]', 'shrink-0', 'resize-y');
  expect(send.querySelector('.lucide-send')).toBeInTheDocument();
  fireEvent.change(input, {target: {value: '整理最新镜头'}});
  fireEvent.click(send);

  const rendered = within(await within(log).findByRole('article', {name: 'AI 回复'}));
  expect(rendered.getByRole('heading', {name: '策划方案'})).toBeVisible();
  expect(rendered.getAllByRole('listitem')).toHaveLength(2);
  expect(rendered.getByText('明确镜头', {selector: 'strong'})).toBeVisible();
  expect(rendered.getByText('take_id', {selector: 'code'})).toBeVisible();
  expect(log).not.toHaveTextContent('**明确镜头**');
});

it('allows dragging or keyboard-adjusting the vertical split handle between chat log and composer', () => {
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'plan.md', title: '策划', body: '原文', saveAction: editable}]}}
    role="director" onSave={vi.fn()} onAssist={vi.fn()}/>);
  const log = screen.getByRole('log', {name: 'AI 协助对话'});
  const separator = screen.getByRole('separator', {name: /上下拖动调整对话区与输入区高度/});
  const input = screen.getByRole('textbox', {name: '协助请求'});
  const composer = input.closest('form')!;
  expect(log.nextElementSibling).toBe(separator);
  expect(separator.nextElementSibling).toBe(composer);

  fireEvent.keyDown(separator, {key: 'ArrowUp'});
  expect(composer.style.height).toBe('48%');
  expect(input).not.toHaveClass('max-h-[140px]');
  expect(input).toHaveClass('flex-1');
  fireEvent.keyDown(separator, {key: 'ArrowDown'});
  expect(composer.style.height).toBe('44%');
  fireEvent.doubleClick(separator);
  expect(composer.style.height).toBe('');
  expect(input).toHaveClass('max-h-[140px]');

  const bounds = vi.spyOn(log.parentElement!, 'getBoundingClientRect').mockReturnValue({
    top: 0, bottom: 500, height: 500, left: 0, right: 400, width: 400, x: 0, y: 0, toJSON: () => ({}),
  });
  const pointer = (target: Element | Window, type: string, clientY: number) => {
    fireEvent(target, Object.assign(new MouseEvent(type, {bubbles: true, clientY}), {pointerId: 1}));
  };
  pointer(separator, 'pointerdown', 280);
  pointer(window, 'pointermove', 200);
  pointer(window, 'pointerup', 200);
  expect(composer.style.height).toBe('60%');
  pointer(window, 'pointermove', 10);
  expect(composer.style.height).toBe('60%');

  pointer(separator, 'pointerdown', 200);
  pointer(window, 'pointermove', 10);
  expect(composer.style.height).toBe('80%');
  pointer(window, 'pointermove', 490);
  expect(composer.style.height).toBe('12%');
  expect(composer).toHaveClass('min-h-min', 'overflow-hidden');
  expect(composer).not.toHaveClass('min-h-0');
  expect(composer).not.toHaveClass('overflow-y-auto');
  expect(within(composer).getByRole('button', {name: '添加附件'})).toBeVisible();
  expect(within(composer).getByRole('button', {name: '选择文件夹'})).toBeVisible();
  expect(within(composer).getByRole('button', {name: '发送给导演'})).toBeVisible();
  pointer(window, 'pointercancel', 490);
  pointer(window, 'pointermove', 200);
  expect(composer.style.height).toBe('12%');
  bounds.mockRestore();
});

it('resizes the document and director columns and resets the xl split template', () => {
  const props = {model: {documents: [{id: 'plan.md', title: '策划', body: '原文', saveAction: editable}]}, onSave: vi.fn()};
  const {rerender} = render(<ControlledDocumentWorkbench {...props}/>);
  const name = {name: '左右拖动调整文档区与导演栏宽度'};
  expect(screen.queryByRole('separator', name)).toBeNull();
  rerender(<ControlledDocumentWorkbench {...props} role="director" onAssist={vi.fn()}/>);

  const grid = screen.getByRole('region', {name: '文档工作台'});
  const separator = within(grid).getByRole('separator', name);
  const columns = () => grid.style.getPropertyValue('--wb-split-cols');
  expect(separator).toHaveAttribute('aria-orientation', 'vertical');
  expect(separator).toHaveClass('hidden', 'xl:flex');
  expect(columns()).toBe('');
  fireEvent.keyDown(separator, {key: 'ArrowRight'});
  expect(columns()).toBe('67% 10px minmax(300px, 1fr)');
  fireEvent.keyDown(separator, {key: 'ArrowLeft'});
  expect(columns()).toBe('63% 10px minmax(300px, 1fr)');

  const bounds = vi.spyOn(grid, 'getBoundingClientRect').mockReturnValue({
    top: 0, bottom: 500, height: 500, left: 100, right: 1100, width: 1000, x: 100, y: 0, toJSON: () => ({}),
  });
  const pointer = (target: Element | Window, type: string, clientX: number) => {
    fireEvent(target, Object.assign(new MouseEvent(type, {bubbles: true, clientX}), {pointerId: 1}));
  };
  pointer(separator, 'pointerdown', 730);
  pointer(window, 'pointermove', 620);
  expect(columns()).toBe('52% 10px minmax(300px, 1fr)');
  pointer(window, 'pointermove', 1000);
  expect(columns()).toBe('75% 10px minmax(300px, 1fr)');
  pointer(window, 'pointermove', 300);
  expect(columns()).toBe('35% 10px minmax(300px, 1fr)');
  pointer(window, 'pointerup', 300);
  pointer(window, 'pointermove', 620);
  expect(columns()).toBe('35% 10px minmax(300px, 1fr)');
  fireEvent.doubleClick(separator);
  expect(columns()).toBe('');
  expect(separator).toHaveAttribute('aria-valuenow', '63');
  bounds.mockRestore();
});

it('resizes the parameters pane with its own separator', () => {
  const props = {model: {documents: []}, onSave: vi.fn()};
  const {rerender} = render(<ControlledDocumentWorkbench {...props}/>);
  const separatorName = {name: '上下拖动调整文档区与参数区高度'};
  expect(screen.queryByRole('separator', separatorName)).toBeNull();

  rerender(<ControlledDocumentWorkbench {...props} parameters={<p>参数内容</p>}/>);
  const separator = screen.getByRole('separator', separatorName);
  const parameters = screen.getByText('参数内容').parentElement!;
  expect(separator.nextElementSibling).toBe(parameters);
  expect(parameters).toHaveClass('xl:max-h-[48%]');
  fireEvent.keyDown(separator, {key: 'End'});
  expect(parameters.style.height).toBe('80%');
  expect(parameters).toHaveClass('xl:max-h-[82%]', 'overflow-y-auto');
  fireEvent.keyDown(separator, {key: 'Escape'});
  expect(parameters.style.height).toBe('');
  fireEvent.keyDown(separator, {key: 'Home'});
  expect(parameters.style.height).toBe('20%');
  fireEvent.keyDown(separator, {key: 'Enter'});
  expect(parameters.style.height).toBe('');
});

it('keeps multiple conversation turns and adopts only the chosen reply as a source draft', async () => {
  const assist = vi.fn().mockResolvedValueOnce('甲版稿件').mockResolvedValueOnce('乙版稿件');
  const save = vi.fn();
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'draft.md', title: '剧本', body: '最初正文', saveAction: editable}]}}
    role="director" onSave={save} onAssist={assist}/>);
  const log = screen.getByRole('log', {name: 'AI 协助对话'});
  const send = (prompt: string) => {
    fireEvent.change(screen.getByLabelText('协助请求'), {target: {value: prompt}});
    fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  };
  send('给出甲版');
  expect(await within(log).findByText('甲版稿件')).toBeVisible();
  send('改为乙版');
  expect(await within(log).findByText('乙版稿件')).toBeVisible();
  expect(within(log).getByText('给出甲版')).toBeVisible();
  expect(within(log).getByText('改为乙版')).toBeVisible();
  expect(within(log).getByText('甲版稿件')).toBeVisible();
  expect(within(log).getAllByRole('button', {name: '采纳并直接保存'})).toHaveLength(2);
  const replies = within(log).getAllByRole('article', {name: 'AI 回复'});
  expect(replies).toHaveLength(2);
  fireEvent.click(within(replies[0]).getByRole('button', {name: '填入草稿'}));
  expect(screen.getByRole('textbox', {name: '剧本'})).toHaveValue('甲版稿件');
  expect(screen.getByRole('button', {name: '源码编辑'})).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', {name: '阅览视图'})).toBeDisabled();
  expect(save).not.toHaveBeenCalled();
  expect(assist).toHaveBeenCalledTimes(2);
  expect(assist.mock.calls[1][0]).toContain('甲版稿件');
  expect(assist.mock.calls[1][0]).toContain('改为乙版');
  fireEvent.click(screen.getByRole('button', {name: '清空记录'}));
  expect(within(log).queryByText('甲版稿件')).toBeNull();
  expect(within(log).queryByText('乙版稿件')).toBeNull();
  expect(screen.getByRole('textbox', {name: '剧本'})).toHaveValue('甲版稿件');
});

it('keeps reply actions bound to their original document when switching tabs', async () => {
  const assist = vi.fn().mockResolvedValue('第一份专属建议');
  const save = vi.fn();
  render(<ControlledDocumentWorkbench model={{documents: [
    {id: 'a.md', title: '第一份', body: '第一份原文', saveAction: editable},
    {id: 'b.md', title: '第二份', body: '第二份原文', saveAction: editable},
  ]}} role="director" onSave={save} onAssist={assist}/>);
  fireEvent.change(screen.getByLabelText('协助请求'), {target: {value: '修订第一份'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  expect(await screen.findByText('第一份专属建议')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '第二份'}));
  expect(screen.getByText('第一份专属建议')).toBeVisible();
  expect(screen.queryByRole('button', {name: '采纳并直接保存'})).toBeNull();
  expect(screen.queryByRole('button', {name: '填入草稿'})).toBeNull();
  expect(screen.getByText('第二份原文')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '第一份'}));
  expect(screen.getByRole('button', {name: '填入草稿'})).toBeVisible();
  expect(save).not.toHaveBeenCalled();
});

it.each([{ctrlKey: true}, {metaKey: true}])('submits assistance with the keyboard shortcut (%j)', async modifier => {
  const assist = vi.fn().mockResolvedValue('快捷提交成功');
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'draft.md', title: '草稿', body: '旧稿'}]}}
    role="executor" onSave={vi.fn()} onAssist={assist}/>);
  const input = screen.getByLabelText('协助请求');
  expect(screen.getByRole('button', {name: '发送给执行助手'}).querySelector('.lucide-send')).toBeInTheDocument();
  fireEvent.change(input, {target: {value: '梳理思路'}});
  fireEvent.keyDown(input, {key: 'Enter'});
  expect(assist).not.toHaveBeenCalled();
  fireEvent.keyDown(input, {key: 'Enter', ...modifier});
  expect(await screen.findByText('快捷提交成功')).toBeVisible();
  expect(assist).toHaveBeenCalledTimes(1);
});

it('appends or replaces AI text locally and clears the dirty marker only on save acknowledgement', async () => {
  let finish!: () => void;
  const save = vi.fn(() => new Promise<void>(resolve => { finish = resolve; }));
  const action = {id: 'save_document', label: '保存', params: {document_id: 'screenplay.md'}};
  const assist = vi.fn().mockResolvedValue('AI 稿件');
  const workbench = (body: string, manifestVersion: number) => <ControlledDocumentWorkbench manifestVersion={manifestVersion}
    model={{documents: [{id: 'screenplay.md', title: '剧本', body, saveAction: action}]}} role="director" onSave={save} onAssist={assist}/>;
  const {rerender} = render(workbench('现有正文', 1));
  const editor = editDocument('剧本');
  fireEvent.change(screen.getByLabelText('协助请求'), {target: {value: '改稿'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  fireEvent.click(await screen.findByRole('button', {name: '追加末尾'}));
  expect(editor).toHaveValue('现有正文\n\nAI 稿件');
  expect(screen.getByText('有未保存修改')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '填入草稿'}));
  expect(editor).toHaveValue('AI 稿件');
  expect(save).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  expect(save).toHaveBeenCalledExactlyOnceWith({...action, params: {...action.params, content: 'AI 稿件'}});
  expect(screen.getByText('有未保存修改')).toBeVisible();
  await act(async () => finish());
  expect(screen.queryByText('有未保存修改')).toBeNull();
  rerender(workbench('AI 稿件', 2));
  expect(editor).toHaveValue('AI 稿件');
  rerender(workbench('适配器重新生成的最新正文', 3));
  expect(editor).toHaveValue('适配器重新生成的最新正文');
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  expect(save).toHaveBeenLastCalledWith({...action, params: {...action.params, content: '适配器重新生成的最新正文'}});
  await act(async () => finish());
});

it('preserves edits made while an older save is in flight and retains drafts after a failed save', async () => {
  let finish!: () => void;
  const save = vi.fn()
    .mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }))
    .mockRejectedValueOnce(new Error('适配器未写入'));
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'draft', title: '剧本', body: '旧稿',
    saveAction: {id: 'save_document', label: '保存'}}]}} onSave={save}/>);
  const editor = editDocument('剧本');
  fireEvent.change(editor, {target: {value: '先提交的稿'}});
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  fireEvent.change(editor, {target: {value: '后来编辑的稿'}});
  await act(async () => finish());
  expect(editor).toHaveValue('后来编辑的稿');
  expect(screen.getByText('有未保存修改')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('适配器未写入'));
  expect(screen.getByText('有未保存修改')).toBeVisible();
});

it('retains the initial text as a draft when a pending save changes the baseline', async () => {
  let finish!: () => void;
  const save = vi.fn(() => new Promise<void>(resolve => { finish = resolve; }));
  const workbench = (body: string, manifestVersion: number) => <ControlledDocumentWorkbench manifestVersion={manifestVersion}
    model={{documents: [{id: 'draft.md', title: '剧本', body, saveAction: editable}]}} onSave={save}/>;
  const {rerender} = render(workbench('旧正文', 1));
  const editor = editDocument('剧本');
  fireEvent.change(editor, {target: {value: '保存中的新稿'}});
  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  fireEvent.change(editor, {target: {value: '旧正文'}});
  await act(async () => finish());
  rerender(workbench('保存中的新稿', 2));
  expect(editor).toHaveValue('旧正文');
  expect(screen.getByText('有未保存修改')).toBeVisible();
});

it('keeps the dirty draft through a manifest refresh and discards it to the latest baseline', () => {
  const save = vi.fn();
  const workbench = (body: string, manifestVersion: number) => <ControlledDocumentWorkbench manifestVersion={manifestVersion}
    model={{documents: [{id: 'draft.md', title: '剧本', body, saveAction: editable}]}} onSave={save}/>;
  const {rerender} = render(workbench('旧正文', 1));
  const editor = editDocument('剧本');
  expect(screen.queryByRole('button', {name: '放弃修改'})).toBeNull();
  fireEvent.change(editor, {target: {value: '未保存草稿'}});
  rerender(workbench('最新正文', 2));
  expect(editor).toHaveValue('未保存草稿');
  expect(screen.getByText('有未保存修改')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name: '放弃修改'}));
  expect(editor).toHaveValue('最新正文');
  expect(screen.queryByText('有未保存修改')).toBeNull();
  expect(screen.queryByRole('button', {name: '放弃修改'})).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

it('loads URL bodies by manifest version, ignores obsolete reads and prefers inline text', async () => {
  let completeOldRead!: (text: string) => void;
  const load = vi.fn().mockImplementationOnce(() => new Promise<string>(resolve => { completeOldRead = resolve; }));
  load.mockResolvedValueOnce('第二版全文').mockResolvedValueOnce('第三版全文');
  const save = vi.fn();
  const workbench = (manifestVersion: number, body?: string) => <ControlledDocumentWorkbench manifestVersion={manifestVersion}
    model={{documents: [{id: 'script.md', title: '剧本', url: '/script', body, saveAction: editable}]}}
    onSave={save} onLoadDocument={load}/>;
  const {rerender} = render(workbench(1));
  expect(screen.getByText('正在读取文档全文')).toBeVisible();
  rerender(workbench(2));
  expect(await screen.findByText('第二版全文')).toBeVisible();
  expect(editDocument('剧本')).toHaveValue('第二版全文');
  await act(async () => completeOldRead('晚到的第一版全文'));
  expect(screen.getByRole('textbox', {name: '剧本'})).toHaveValue('第二版全文');
  rerender(workbench(3));
  expect(await screen.findByRole('textbox', {name: '剧本'})).toHaveValue('第三版全文');
  rerender(workbench(4, '清单提供的最新正文'));
  expect(screen.getByRole('textbox', {name: '剧本'})).toHaveValue('清单提供的最新正文');
  expect(load.mock.calls).toEqual([['/script'], ['/script'], ['/script']]);
});

it('shows read-only previews and opens full text on demand', async () => {
  const load = vi.fn().mockResolvedValue('只读文档全文');
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'notes.md', title: '笔记', preview: '内容预览', url: '/notes'}]}}
    onSave={vi.fn()} onLoadDocument={load}/>);
  expect(screen.getByText('内容预览')).toBeVisible();
  expect(load).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name: '读取文档'}));
  expect(await screen.findByText('只读文档全文')).toBeVisible();
  expect(screen.queryByText('内容预览')).toBeNull();
});

it('repairs validation errors with the current draft and adopts JSON without fences in one save', async () => {
  const json = '{\n  "project_id": "demo"\n}';
  const fenced = '改好的配置如下\n```json\n' + json + '\n```\n请检查。';
  const assist = vi.fn().mockResolvedValue(fenced);
  let acknowledge!: () => void;
  const save = vi.fn(() => new Promise<void>(resolve => { acknowledge = resolve; }));
  const saveAction = {id: 'save_document', label: '保存文档', params: {document_id: 'project.json'}};
  render(<ControlledDocumentWorkbench model={{
    documents: [{id: 'project.json', title: '项目配置', body: '{}', saveAction}],
    checked: true,
    diagnostics: [{severity: 'error', message: '缺少 project_id'}, {severity: 'warning', message: '建议补充标题'}],
  }} role="director" onAssist={assist} onSave={save}/>);
  const editor = editDocument('项目配置');
  fireEvent.change(editor, {target: {value: '{"draft": true}'}});
  fireEvent.click(screen.getByRole('button', {name: '让 AI 修复当前校验错误'}));
  expect(within(screen.getByRole('log', {name: 'AI 协助对话'})).getByText(/缺少 project_id/)).toBeVisible();
  expect(screen.getByText('缺少 project_id', {exact: false, selector: 'li'})).toHaveClass('text-status-failed-fg');
  expect(screen.getByText('建议补充标题', {exact: false, selector: 'li'})).toHaveClass('text-status-processing-fg');
  expect(assist).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('缺少 project_id'), {
    document_id: 'project.json', document_content: '{"draft": true}', diagnostics: ['缺少 project_id'],
  });
  fireEvent.click(await screen.findByRole('button', {name: '采纳并直接保存'}));
  expect(editor).toHaveValue(json);
  expect(save).toHaveBeenCalledExactlyOnceWith({...saveAction, params: {...saveAction.params, content: json}});
  expect(screen.getByText('有未保存修改')).toBeVisible();
  await act(async () => acknowledge());
  expect(screen.queryByText('有未保存修改')).toBeNull();
});

it('unwraps unlabelled JSON fences, noisy prose, think blocks, trailing commas, and preserves Markdown fences', () => {
  const fenced = '```\n{"ok":true}\n```';
  expect(unwrapFence(fenced, 'PROJECT.JSON')).toBe('{"ok":true}');
  expect(unwrapFence(fenced, 'draft.md')).toBe(fenced);
  expect(unwrapFence('{"ok":true}', 'project.json')).toBe('{"ok":true}');
  expect(unwrapFence('<think>plan</think>\n好的，编译结果如下：\n{"project_id":"demo","sequences":[],}\n请确认。', 'project.json'))
    .toBe('{"project_id":"demo","sequences":[]}');
  expect(unwrapFence('```bash\necho hi\n```\n说明文字\n```jsonc\n{"project_id":"demo","ok":true,}\n```', 'project.json'))
    .toBe('{"project_id":"demo","ok":true}');
  expect(unwrapFence('[{"valid":true}]', 'project.json')).toBe('[{"valid":true}]');
});

it('auto-merges partial voice_assets repair fragments into full project.json and blocks unrelated fragments', () => {
  const full = JSON.stringify({
    project_id: 'snow_winter',
    voice_assets: [{id: 'S0', role: 'narrator', save_as: 'S0.wav', instruct: 'warm'}],
    sequences: [{id: 'S01', prompt: 'snow'}],
  });
  const partialS0 = JSON.stringify({
    id: 'S0',
    role: 'narrator',
    instruct: '温润知性女声',
    sample_text: '大雪明明叫十一月节，可今年偏偏还是农历十月廿九。',
  });
  const merged = mergeOrGuardProjectJson(full, partialS0);
  expect(merged.ok).toBe(true);
  if (merged.ok) {
    const parsed = JSON.parse(merged.text);
    expect(parsed.project_id).toBe('snow_winter');
    expect(parsed.sequences).toEqual([{id: 'S01', prompt: 'snow'}]);
    expect(parsed.voice_assets[0].sample_text).toContain('大雪明明叫十一月节');
    expect(merged.notice).toContain('自动合并');
  }
  const unrelated = mergeOrGuardProjectJson(full, '{"foo":"bar"}');
  expect(unrelated.ok).toBe(false);
});

it('compiles the latest source drafts and original project JSON, then saves the config before validating', async () => {
  const original = '{"initial":true}';
  const compiled = '{"sequences":[]}';
  const assist = vi.fn().mockResolvedValue('```json\n' + compiled + '\n```');
  let acknowledge!: () => void;
  const save = vi.fn(() => new Promise<void>(resolve => { acknowledge = resolve; }));
  const validate = vi.fn();
  const load = vi.fn((url: string) => Promise.resolve(url === '/project' ? original : '远程剧本正文'));
  render(<ControlledDocumentWorkbench model={{
    documents: [
      {id: 'project.json', title: '项目配置', url: '/project', saveAction: {...editable, params: {document_id: 'project.json'}}},
      {id: 'plan.md', title: '策划', body: '旧策划正文', saveAction: editable},
      {id: 'script.md', title: '剧本', url: '/script', saveAction: editable},
      {id: 'outline.txt', title: '补充大纲', body: '另一个来源'},
      {id: 'side.json', title: '其它配置', body: '这段不发送'},
    ],
    diagnostics: [{severity: 'error', message: 'sequences 缺失'}],
  }} role="director" onLoadDocument={load} onAssist={assist} onSave={save} onValidate={validate}/>);
  expect(screen.getByRole('button', {name: '高级文件'})).toHaveAttribute('aria-expanded', 'false');
  const plan = editDocument('策划');
  const excerpt = '稿'.repeat(12000);
  fireEvent.change(plan, {target: {value: excerpt + '超出节选的部分'}});
  fireEvent.click(screen.getByRole('button', {name: '编译为可执行配置'}));
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith({
    ...editable, params: {document_id: 'project.json', content: compiled},
  }));
  expect(load.mock.calls.flat()).toEqual(expect.arrayContaining(['/project', '/script']));
  expect(assist).toHaveBeenCalledExactlyOnceWith(
    expect.stringContaining('完整编译并补全 project.json'),
    {
      document_id: 'project.json', diagnostics: ['sequences 缺失'],
      compile_context: '策划（plan.md）\n' + excerpt + '\n\n剧本（script.md）\n远程剧本正文\n\n补充大纲（outline.txt）\n另一个来源\n\nproject.json 原文\n' + original,
    },
  );
  expect(screen.getByRole('textbox', {name: '项目配置'})).toHaveValue(compiled);
  expect(screen.getByText('有未保存修改')).toBeVisible();
  expect(validate).not.toHaveBeenCalled();
  await act(async () => acknowledge());
  expect(validate).toHaveBeenCalledTimes(1);
  expect(screen.queryByText('有未保存修改')).toBeNull();
});

it('compiles the latest two completed discussion turns within 8000 characters without adopting them first', async () => {
  const original = '{"initial":true}';
  const compiled = '{"title":"最新方案","sequences":[]}';
  const longAnswer = '最新方案保留无旁白，采用两段倒叙。' + '进一步细化场景。'.repeat(1800);
  const assist = vi.fn()
    .mockResolvedValueOnce('已淘汰的早期方案')
    .mockResolvedValueOnce('保留开场环境声。')
    .mockResolvedValueOnce(longAnswer)
    .mockRejectedValueOnce(new Error('这次讨论未完成'))
    .mockResolvedValueOnce(compiled);
  let acknowledge!: () => void;
  const save = vi.fn(() => new Promise<void>(resolve => { acknowledge = resolve; }));
  const validate = vi.fn();
  render(<ControlledDocumentWorkbench model={{documents: [
    {id: 'plan.md', title: '策划', body: '左侧策划正文', saveAction: editable},
    {id: 'project.json', title: '配置', body: original, saveAction: {...editable, params: {document_id: 'project.json'}}},
  ]}} role="director" onAssist={assist} onSave={save} onValidate={validate}/>);

  const input = screen.getByRole('textbox', {name: '协助请求'});
  const send = screen.getByRole('button', {name: '发送给导演'});
  const ask = (request: string) => {
    fireEvent.change(input, {target: {value: request}});
    fireEvent.click(send);
  };
  ask('第一轮初稿');
  expect(await screen.findByText('已淘汰的早期方案')).toBeVisible();
  ask('第二轮确认声音');
  expect(await screen.findByText('保留开场环境声。')).toBeVisible();
  ask('第三轮定稿');
  expect(await screen.findByText(/最新方案保留无旁白/)).toBeVisible();
  ask('没有回复的请求');
  expect(await screen.findByRole('alert')).toHaveTextContent('这次讨论未完成');
  expect(save).not.toHaveBeenCalled();

  const compile = screen.getByRole('button', {name: '编译为可执行配置'});
  expect(compile.closest('section')).toHaveAttribute('aria-label', '文档创作');
  expect(compile).toHaveAttribute('title', '根据左侧文档与右侧最新讨论，自动生成并保存 project.json');
  expect(compile.querySelector('.lucide-cpu')).toBeInTheDocument();
  fireEvent.click(compile);
  await waitFor(() => expect(save).toHaveBeenCalledExactlyOnceWith({
    ...editable, params: {document_id: 'project.json', content: compiled},
  }));

  const context: string = assist.mock.lastCall?.[1].compile_context;
  const sections = context.split('\n\n右侧最近已完成的讨论\n');
  expect(sections[0]).toEqual('策划（plan.md）\n左侧策划正文\n\nproject.json 原文\n' + original);
  expect(sections[1]).toContain('用户：第二轮确认声音\nAI：保留开场环境声。');
  expect(sections[1]).toContain('用户：第三轮定稿\nAI：最新方案保留无旁白，采用两段倒叙。');
  expect(sections[1]).not.toMatch(/第一轮初稿|已淘汰的早期方案|没有回复的请求/);
  expect(('右侧最近已完成的讨论\n' + sections[1]).length).toBeLessThanOrEqual(8000);
  expect(sections[1]).toMatch(/…$/);
  expect(assist).toHaveBeenCalledTimes(5);
  expect(screen.getByRole('textbox', {name: '配置'})).toHaveValue(compiled);
  expect(validate).not.toHaveBeenCalled();
  await act(async () => acknowledge());
  expect(validate).toHaveBeenCalledOnce();
});

it.each(['{"invalid":', '[{"valid":true}]'])('shows invalid compile output for inspection without writing it (%s)', async raw => {
  const save = vi.fn();
  const validate = vi.fn();
  render(<ControlledDocumentWorkbench model={{documents: [
    {id: 'project.json', title: '配置', body: '{"keep":true}', saveAction: editable},
    {id: 'draft.md', title: '策划', body: '最新策划', saveAction: editable},
  ]}} role="director" onAssist={vi.fn().mockResolvedValue(raw)} onSave={save} onValidate={validate}/>);
  fireEvent.click(screen.getByRole('button', {name: '编译为可执行配置'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('AI 未返回合法的 JSON 对象');
  expect(screen.getByText(raw)).toBeVisible();
  expect(screen.queryByRole('button', {name: '采纳并直接保存'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name: '高级文件'}));
  fireEvent.click(screen.getByRole('menuitem', {name: /配置/}));
  expect(editDocument('配置')).toHaveValue('{"keep":true}');
  expect(save).not.toHaveBeenCalled();
  expect(validate).not.toHaveBeenCalled();
});

it('locks gated stages in StageStepper and separates audition takes from final tracks in AudioDeckSurface', () => {
  const onSelect = vi.fn();
  render(<>
    <StageStepper layoutMode="pipeline"
      stages={[
        {id: 'gate4', title: '试音选角与配音预合成', order: 4, stage_group: 'execution', surfaces: ['audio_deck']},
        {id: 'gate5', title: '开拍前听音与分镜渲染', order: 5, stage_group: 'execution', surfaces: ['video_review']},
      ]}
      statuses={{gate4: 'in_progress', gate5: 'pending'}}
      stageGates={{
        gate4: {unlocked: true},
        gate5: {unlocked: false, reason: '请先点击「预合成旁白与台词 WAV」'},
      }}
      activeStage="gate4"
      onSelect={onSelect}/>
    <AudioDeckSurface model={{
      auditions: [{id: 'S0', title: 'S0', takes: [{id: 'A', title: '沉厚稳重', selected: true}]}],
      tracks: [{id: 'S01', title: 'S01', duration: 6.5}],
    }} onAction={vi.fn()}/>
  </>);
  const lockedBtn = screen.getByRole('button', {name: /开拍前听音与分镜渲染/});
  expect(lockedBtn).toBeDisabled();
  expect(lockedBtn).toHaveAttribute('title', '请先点击「预合成旁白与台词 WAV」');
  fireEvent.click(lockedBtn);
  expect(onSelect).not.toHaveBeenCalled();
  expect(screen.getByText(/试音选角池（仅用于音色定角与克隆，不会混入成片）/)).toBeVisible();
  expect(screen.getByText(/成片配音轨（旁白 \/ 台词 WAV，将混入最终成片）/)).toBeVisible();
});

it('blocks destructive project.json overwrite on empty sequences, top-level-only fragments, or invalid current draft', async () => {
  const {mergeOrGuardProjectJson} = await import('./DocumentWorkbenchSurface');
  const fullProject = JSON.stringify({
    project_id: 'demo',
    image_assets: [{id: 'scene1', save_as: 'scene1.png'}],
    sequences: [{id: 'S01', segments: [{duration: 6}]}],
  });
  const emptySeqs = mergeOrGuardProjectJson(fullProject, JSON.stringify({project_id: 'demo', sequences: []}));
  expect(emptySeqs.ok).toBe(false);
  const pidOnly = mergeOrGuardProjectJson(fullProject, JSON.stringify({project_id: 'demo'}));
  expect(pidOnly.ok).toBe(false);
  const brokenDraft = '{"project_id": "demo", "sequences": [{"id": "S01"}';
  const partialOverBroken = mergeOrGuardProjectJson(brokenDraft, JSON.stringify({id: 'S0', instruct: '低沉'}));
  expect(partialOverBroken.ok).toBe(false);
  const fullOverBroken = mergeOrGuardProjectJson(brokenDraft, fullProject);
  expect(fullOverBroken.ok).toBe(true);
});

it('renders file_upload control when visible_when matches, invokes onUpload, previews audio, and clears cleanly', () => {
  const onUpload = vi.fn();
  const onChange = vi.fn();
  const fields: ParameterField[] = [
    {
      id: 'mode',
      type: 'segmented',
      label: '创作模式',
      options: [
        {value: 'text_to_music', label: '原创写歌'},
        {value: 'cover', label: '参考曲扒谱翻唱'},
      ],
    },
    {
      id: 'reference_audio',
      type: 'file_upload',
      kind: 'audio',
      label: '参考音频（扒谱源曲）',
      visible_when: {mode: 'cover'},
    },
  ];
  const {rerender} = render(
    <ParameterFormSurface
      fields={fields}
      values={{mode: 'text_to_music', reference_audio: ''}}
      onChange={onChange}
      onUpload={onUpload}
    />,
  );
  expect(screen.queryByLabelText('参考音频（扒谱源曲）')).toBeNull();

  rerender(
    <ParameterFormSurface
      fields={fields}
      values={{mode: 'cover', reference_audio: ''}}
      onChange={onChange}
      onUpload={onUpload}
    />,
  );
  const input = screen.getByLabelText('参考音频（扒谱源曲）') as HTMLInputElement;
  const mp3 = new File([new Uint8Array([1, 2, 3])], '初恋.mp3', {type: 'audio/mpeg'});
  fireEvent.change(input, {target: {files: [mp3]}});
  expect(onUpload).toHaveBeenCalledExactlyOnceWith(fields[1], mp3);

  rerender(
    <ParameterFormSurface
      fields={fields}
      values={{mode: 'cover', reference_audio: 'uploads/初恋.mp3'}}
      filePreviews={{reference_audio: {name: '初恋.mp3', url: '/studio-plugins/ai-music-studio/media?path=x'}}}
      onChange={onChange}
      onUpload={onUpload}
    />,
  );
  expect(screen.getByText('初恋.mp3')).toBeVisible();
  const previewAudio = screen.getByLabelText('初恋.mp3');
  expect(previewAudio.tagName).toBe('AUDIO');
  expect(previewAudio).toHaveAttribute('preload', 'metadata');
  fireEvent.click(screen.getByRole('button', {name: '清除参考音频（扒谱源曲）'}));
  expect(onChange).toHaveBeenCalledWith('reference_audio', '');
});

it('scrolls the delivery article once per focus token and respects reduced motion', () => {
  const surface = (deliveryFocusToken: number) => <VideoReviewSurface deliveryFocusToken={deliveryFocusToken} onAction={vi.fn()}
    model={{clips: [], delivery: {mode: 'both', jianyingReady: true, jianyingSummary: '', files: [], checklist: [],
      folders: [{id: 'root', label: '项目目录', ready: true, subdir: ''}]}}}/>;
  const {rerender} = render(surface(0));
  const scroll = vi.fn();
  screen.getByRole('article', {name: '最终交付包'}).scrollIntoView = scroll;
  const classes = document.documentElement.classList;
  const wasReduced = classes.contains('no-motion');
  classes.add('no-motion');
  try {
    rerender(surface(0));
    expect(scroll).not.toHaveBeenCalled();
    rerender(surface(1));
    expect(scroll).toHaveBeenCalledWith({behavior: 'auto', block: 'start'});
    rerender(surface(1));
    expect(scroll).toHaveBeenCalledTimes(1);
    rerender(surface(2));
    expect(scroll).toHaveBeenCalledTimes(2);
  } finally {
    classes.toggle('no-motion', wasReduced);
  }
});

it('renders VideoReviewSurface delivery bundle with checklist, subtitle downloads, and open-folder actions', () => {
  const openFolder = vi.fn();
  render(
    <VideoReviewSurface
      model={{
        clips: [],
        delivery: {
          mode: 'both',
          jianyingReady: true,
          jianyingSummary: '跨电脑剪映草稿包已就绪：双击 一键导入剪映.cmd 即可导入',
          checklist: [
            {id: 'docs', label: '剧本与分镜文案', ready: true, detail: '01_screenplay.md'},
            {id: 'subtitles', label: 'ASS 装载字幕', ready: true, detail: 'dxfdy_MASTER.ass'},
          ],
          files: [
            {id: 'ass', label: 'ASS 装载字幕 (dxfdy_MASTER.ass)', url: '/studio-plugins/ai-film-studio/media?path=sub.ass', kind: 'subtitle'},
          ],
          folders: [
            {id: 'root', label: '打开整个项目文件夹（发同事整包）', subdir: '', ready: true},
            {id: 'jy', label: '打开 06_jianying_draft 剪映包', subdir: '06_jianying_draft', ready: true},
          ],
        },
      }}
      onAction={vi.fn()}
      onOpenFolder={openFolder}
    />,
  );
  expect(screen.getByText('全量项目交付资料包（文案 + 全部素材）')).toBeVisible();
  expect(screen.getByText('剧本与分镜文案')).toBeVisible();
  expect(screen.getByRole('link', {name: /ASS 装载字幕/})).toHaveAttribute('href', '/studio-plugins/ai-film-studio/media?path=sub.ass');
  fireEvent.click(screen.getByRole('button', {name: '打开 06_jianying_draft 剪映包'}));
  expect(openFolder).toHaveBeenCalledWith('06_jianying_draft');
});

it('uses preload="none" on WaveformPlayer and StudioImage shows error fallback cleanly', () => {
  const {container} = render(<div>
    <AudioDeckSurface model={{auditions: [], tracks: [{id: 'track-1', title: '旁白轨', url: 'http://localhost:3000/a.wav', duration: 6}]}} onAction={vi.fn()}/>
    <ImageGallerySurface items={[{id: 'img-1', title: '定妆照', url: 'http://localhost:3000/missing.png'}]} onAction={vi.fn()}/>
  </div>);
  const audio = container.querySelector('audio');
  expect(audio).toHaveAttribute('preload', 'none');
  const img = screen.getByRole('img', {name: '定妆照'});
  fireEvent.error(img);
  expect(screen.getByText('图片加载失败')).toBeVisible();
});

it('navigates between gallery images in lightbox with ArrowRight and ArrowLeft', () => {
  render(<ImageGallerySurface items={[
    {id: 'img-1', title: '图一', url: 'http://localhost:3000/1.png'},
    {id: 'img-2', title: '图二', url: 'http://localhost:3000/2.png'},
  ]} onAction={vi.fn()}/>);
  fireEvent.click(screen.getByRole('button', {name: '放大 图一'}));
  const dialog = screen.getByRole('dialog', {name: '图片预览'});
  expect(within(dialog).getByText('1 / 2')).toBeVisible();
  expect(within(dialog).getByText('图一')).toBeVisible();
  fireEvent.keyDown(dialog, {key: 'ArrowRight'});
  expect(within(dialog).getByText('2 / 2')).toBeVisible();
  expect(within(dialog).getByText('图二')).toBeVisible();
  fireEvent.keyDown(dialog, {key: 'ArrowLeft'});
  expect(within(dialog).getByText('1 / 2')).toBeVisible();
});

it('saves dirty document with Ctrl+S and preserves edited text without flash', async () => {
  const save = vi.fn().mockResolvedValue(undefined);
  render(<ControlledDocumentWorkbench model={{documents: [{id: 'plan.md', title: '策划', body: '旧正文', saveAction: editable}]}}
    onSave={save}/>);
  const editor = editDocument('策划');
  fireEvent.change(editor, {target: {value: '新正文'}});
  await act(async () => {
    fireEvent.keyDown(editor, {key: 's', ctrlKey: true});
  });
  expect(save).toHaveBeenCalledWith(expect.objectContaining({id: 'save_document', params: {content: '新正文'}}));
  expect(editor).toHaveValue('新正文');
});

it('renders tool_events, written_documents, and per-turn error card cleanly, and switches to storyboard after clean compile', async () => {
  const compiled = JSON.stringify({project_id: 'demo', sequences: [{id: 's1'}]});
  const save = vi.fn().mockResolvedValue(undefined);
  const validate = vi.fn().mockResolvedValue(undefined);
  const assist = vi.fn()
    .mockResolvedValueOnce({
      text: '已读取本地文件并更新剧本。',
      tool_events: [{tool: 'read_local_file', args_summary: 'plan.md', ok: true, summary: 'read 12 lines'}],
      written_documents: ['01_screenplay.md'],
    })
    .mockRejectedValueOnce(new Error('signal timed out'))
    .mockResolvedValueOnce({text: compiled, validation_passed: true, validation_errors: []});
  render(<ControlledDocumentWorkbench model={{documents: [
    {id: '02_storyboard_prompts.md', title: '分镜与提示词全稿', body: '（待闸门 ① 剧本确认后生成。）', saveAction: editable},
    {id: '01_screenplay.md', title: '剧本', body: '剧本正文', saveAction: editable},
    {id: 'project.json', title: '项目配置', body: '{}', saveAction: {id: 'save_document', label: '保存', params: {document_id: 'project.json'}}},
  ]}} role="director" onSave={save} onValidate={validate} onAssist={assist}/>);

  fireEvent.change(screen.getByRole('textbox', {name: '协助请求'}), {target: {value: '读取本地文件并润色'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  expect(await screen.findByText(/read_local_file\(plan\.md\)/)).toBeVisible();
  expect(screen.getByText('Agent 已直接更新文档：01_screenplay.md')).toBeVisible();

  fireEvent.click(screen.getByRole('button', {name: '编译为可执行配置'}));
  expect(await screen.findByLabelText('失败详情')).toHaveTextContent('请求超时（signal timed out）');

  fireEvent.click(screen.getByRole('button', {name: '编译为可执行配置'}));
  await waitFor(() => expect(save).toHaveBeenCalledWith(expect.objectContaining({
    id: 'save_document', params: {document_id: 'project.json', content: compiled},
  })));
  await waitFor(() => expect(validate).toHaveBeenCalledTimes(1));
  expect(await screen.findByText('已编译 project.json 并同步生成「分镜与提示词全稿」。')).toBeVisible();
});
