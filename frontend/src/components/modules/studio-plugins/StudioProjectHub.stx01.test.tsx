import {act, fireEvent, render, screen, within} from '@testing-library/react';
import {expect, it, vi} from 'vitest';
import VideoReviewSurface from '@/components/studio-surfaces/VideoReviewSurface';
import StudioProjectHub from './StudioProjectHub';
import {studioApi, type Plugin, type StudioTelemetry} from './studioPluginApi';

const plugin: Plugin = {
  source_type: 'local', plugin_dir: 'synthetic',
  bindings: {director_connection_id: '', executor_connection_id: '', compute_connection_id: '', comfy_root_override: '', workspace_dir_override: ''},
  manifest: {id: 'music', name: '合成音乐', version: '1.0.0', icon: 'music', layout_mode: 'pipeline',
    stages: [], surfaces: [], compute_profiles: [], model_roles: []},
};

function markPlaying(media: HTMLMediaElement) {
  Object.defineProperty(media, 'paused', {configurable: true, value: false});
  fireEvent.play(media);
}

it('STX01 R08: coordinates quick audio and every clip in a sequence without accepting a stale rejection', async () => {
  let rejectFirst!: (error: Error) => void;
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play')
    .mockImplementation(function (this: HTMLMediaElement) { markPlaying(this); return Promise.resolve(); })
    .mockImplementationOnce(function (this: HTMLMediaElement) {
      markPlaying(this);
      return new Promise((_, reject) => { rejectFirst = reject; });
    });
  const pause = vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(function (this: HTMLMediaElement) {
    Object.defineProperty(this, 'paused', {configurable: true, value: true});
    this.dispatchEvent(new Event('pause'));
  });
  const view = render(<>
    <StudioProjectHub plugin={plugin} projects={[
      {id: 'a', title: '片段甲', previewAudio: '/synthetic-a.mp3'},
      {id: 'b', title: '片段乙', previewAudio: '/synthetic-b.mp3'},
    ]} canCreate={false} onSelectProject={vi.fn()} onOpenPreflight={vi.fn()}/>
    <VideoReviewSurface model={{clips: [
      {id: 'one', title: '镜头一', url: '/synthetic-one.mp4'},
      {id: 'two', title: '镜头二', url: '/synthetic-two.mp4'},
    ]}} onAction={vi.fn()}/>
  </>);
  const audio = () => view.container.querySelector<HTMLAudioElement>('audio')!;
  const queue = () => screen.getByLabelText<HTMLVideoElement>('分镜连播');
  try {
    fireEvent.click(screen.getByRole('button', {name: '顺序连播'}));
    const firstVideo = queue();
    expect(firstVideo).toHaveAttribute('autoplay');
    expect(firstVideo).toHaveAttribute('preload', 'none');
    markPlaying(firstVideo);

    fireEvent.click(screen.getByRole('button', {name: '快速试听 片段甲'}));
    const firstAudio = audio();
    expect(firstAudio).toHaveAttribute('preload', 'none');
    expect(firstVideo.paused).toBe(true);
    fireEvent.click(screen.getByRole('button', {name: '快速试听 片段乙'}));
    expect(firstAudio).not.toBeInTheDocument();
    expect(firstAudio.paused).toBe(true);
    const secondAudio = audio();

    await act(async () => { rejectFirst(new DOMException('replaced', 'AbortError')); });
    expect(audio()).toBe(secondAudio);
    expect(screen.getByRole('button', {name: '暂停试听 片段乙'})).toBeEnabled();
    markPlaying(firstVideo);
    expect(secondAudio.paused).toBe(true);
    expect(screen.getByRole('button', {name: '快速试听 片段乙'})).toBeEnabled();

    fireEvent.ended(firstVideo);
    const secondVideo = queue();
    expect(secondVideo).not.toBe(firstVideo);
    expect(secondVideo).toHaveAttribute('src', '/synthetic-two.mp4');
    fireEvent.click(screen.getByRole('button', {name: '快速试听 片段乙'}));
    const thirdAudio = audio();
    markPlaying(secondVideo);
    expect(thirdAudio.paused).toBe(true);
    expect(screen.getByRole('button', {name: '快速试听 片段乙'})).toBeEnabled();

    fireEvent.click(screen.getByRole('button', {name: '快速试听 片段甲'}));
    const lastAudio = audio();
    expect(secondVideo.paused).toBe(true);
    view.unmount();
    expect(lastAudio.paused).toBe(true);
  } finally {
    view.unmount();
    pause.mockRestore();
    play.mockRestore();
  }
});

const projects = [
  {id: 'draft', title: '草稿', sequenceCount: 5, stagesTotal: 4, stagesCompleted: 2},
  {id: 'master', title: '成片', sequenceCount: 3, stagesTotal: 4, hasMaster: true},
];

it('replaces the four local KPIs with their own telemetry values, units, deltas and trends', async () => {
  let deliver!: (snapshot: StudioTelemetry) => void;
  const telemetry = vi.spyOn(studioApi, 'telemetry').mockReturnValue(new Promise(resolve => { deliver = resolve; }));
  try {
    render(<StudioProjectHub plugin={plugin} projects={projects} canCreate={false} onSelectProject={vi.fn()} onOpenPreflight={vi.fn()}/>);
    const region = screen.getByRole('region', {name: '项目指标'});
    const cards = within(region).getAllByRole('article');
    expect(cards).toHaveLength(4);
    expect(cards.map(card => card.querySelector('.ap-kpi-val b')?.textContent)).toEqual(['1', '8', '3', '50']);
    expect(telemetry).toHaveBeenCalledTimes(1);

    await act(async () => deliver({
      voxcpm2: {ready: false, model_dir: '', label: ''}, throughput_tps: 0,
      kpis: {
        active_projects: {value: 17, unit: '项', delta: '+2', up: true, spark: [12, 15, 17]},
        weekly_shots: {value: 0, unit: '镜', delta: '−8', up: false, spark: [8, 0]},
        avg_gate_minutes: {value: 3.5, unit: '分钟', delta: '−1.5', up: false, spark: [5, 3.5]},
        retry_rate_pct: {value: 12.5, unit: '%', delta: '+0.5', up: true, spark: [12, 12.5]},
      },
    }));
    expect(cards.map(card => card.querySelector('.k-lbl')?.textContent)).toEqual(['活跃项目', '本周镜头', '平均闸门耗时', '重试率']);
    expect(cards.map(card => card.querySelector('.ap-kpi-val')?.textContent)).toEqual(['17项', '0镜', '3.5分钟', '12.5%']);
    expect(cards.map(card => card.querySelector('.ap-delta')?.textContent)).toEqual(['+2', '−8', '−1.5', '+0.5']);
    expect(cards.map(card => card.querySelector('.ap-delta')?.classList.contains('up'))).toEqual([true, false, false, true]);
    for (const card of cards) {
      const spark = card.querySelector('.ap-spark')!;
      const end = spark.querySelector('.ln')!.getAttribute('points')!.split(' ').pop();
      const dot = spark.querySelector('circle')!;
      expect(end).toBe(`${dot.getAttribute('cx')},${dot.getAttribute('cy')}`);
    }
  } finally { telemetry.mockRestore(); }
});

it('keeps project-derived KPIs independent of search when telemetry is offline', async () => {
  const telemetry = vi.spyOn(studioApi, 'telemetry').mockRejectedValue(new Error('offline'));
  try {
    await act(async () => { render(<StudioProjectHub plugin={plugin} projects={projects} canCreate={false}
      onSelectProject={vi.fn()} onOpenPreflight={vi.fn()}/>); });
    fireEvent.change(screen.getByRole('searchbox', {name: '搜索项目'}), {target: {value: 'master'}});
    expect(within(screen.getByRole('list', {name: '项目列表'})).getAllByRole('listitem')).toHaveLength(1);
    const cards = within(screen.getByRole('region', {name: '项目指标'})).getAllByRole('article');
    expect(cards.map(card => card.querySelector('.ap-kpi-val')?.textContent)).toEqual(['1个', '8镜', '3阶段/项目', '50%']);
    expect(cards.map(card => card.querySelector('.k-lbl')?.textContent)).toEqual(['活跃项目', '在册镜头', '平均完成阶段', '项目交付率']);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  } finally { telemetry.mockRestore(); }
});
