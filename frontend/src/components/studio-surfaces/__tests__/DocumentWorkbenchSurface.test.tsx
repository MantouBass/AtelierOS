import {act, fireEvent, render, screen} from '@testing-library/react';
import {expect, it, vi} from 'vitest';
import DocumentWorkbenchSurface from '../DocumentWorkbenchSurface';

it('validates project.json once after each successful manual save or direct adoption', async () => {
  let acknowledge!: () => void;
  const onSave = vi.fn(() => new Promise<void>(resolve => { acknowledge = resolve; }));
  const onValidate = vi.fn().mockResolvedValue(undefined);
  const original = '{"title":"旧配置"}';
  const revised = '{"title":"已修复配置"}';
  const saveAction = {id: 'save_document', label: '保存文档', params: {document_id: 'project.json'}};
  render(<DocumentWorkbenchSurface model={{documents: [{id: 'project.json', title: '配置', body: original, saveAction}]}}
    drafts={{}} onDraftChange={vi.fn()} manifestVersion={1} role="director"
    onAssist={vi.fn().mockResolvedValue(revised)} onSave={onSave} onValidate={onValidate}/>);

  fireEvent.click(screen.getByRole('button', {name: '保存文档'}));
  expect(onSave).toHaveBeenCalledExactlyOnceWith({...saveAction, params: {...saveAction.params, content: original}});
  expect(onValidate).not.toHaveBeenCalled();
  await act(async () => acknowledge());
  expect(onValidate).toHaveBeenCalledTimes(1);

  fireEvent.change(screen.getByRole('textbox', {name: '协助请求'}), {target: {value: '修复配置'}});
  fireEvent.click(screen.getByRole('button', {name: '发送给导演'}));
  fireEvent.click(await screen.findByRole('button', {name: '采纳并直接保存'}));
  expect(onSave).toHaveBeenCalledTimes(2);
  expect(onSave).toHaveBeenLastCalledWith({...saveAction, params: {...saveAction.params, content: revised}});
  expect(onValidate).toHaveBeenCalledTimes(1);
  await act(async () => acknowledge());
  expect(onValidate).toHaveBeenCalledTimes(2);
});

it('supports dragging text, pasting images, picking mixed folders, and forwarding multimodal attachments to onAssist', async () => {
  const onAssist = vi.fn().mockResolvedValue('已吸收图文参考');
  const onParseAttachments = vi.fn().mockImplementation(async (files: File[]) => ({
    attachments: files.map(file => {
      const name = (file as File & {webkitRelativePath?: string}).webkitRelativePath || file.name;
      if (file.type.startsWith('image/')) {
        return {
          name, kind: 'image' as const, content: '', media_type: 'image/png', data: 'iVBORw0KGgo=',
          width: 640, height: 360, char_count: 0, original_chars: 0, truncated: false, size_bytes: 2048,
        };
      }
      if (name.endsWith('.pdf')) {
        return {
          name, kind: 'file' as const, content: `[文件附件] ${name}`, media_type: 'application/pdf', data: '',
          width: 0, height: 0, char_count: 16, original_chars: 16, truncated: false, size_bytes: 102400,
        };
      }
      return {
        name, kind: 'text' as const, content: `内容:${file.name}`, media_type: 'text/plain', data: '',
        width: 0, height: 0, char_count: (`内容:${file.name}`).length, original_chars: (`内容:${file.name}`).length,
        truncated: false, size_bytes: file.size || 12,
      };
    }),
    skipped: [],
  }));

  render(<DocumentWorkbenchSurface
    model={{documents: [{id: '01_screenplay.md', title: '剧本', body: '# 初稿'}]}}
    drafts={{}} onDraftChange={vi.fn()} manifestVersion={1} role="director"
    onAssist={onAssist} onParseAttachments={onParseAttachments} onSave={vi.fn()}/>);

  // 1. Drag and drop a text file onto the composer
  const textbox = screen.getByRole('textbox', {name: '协助请求'});
  const form = textbox.closest('form')!;
  const dropped = new File(['第一场 夜雨'], 'outline.txt', {type: 'text/plain'});
  await act(async () => {
    fireEvent.drop(form, {dataTransfer: {files: [dropped], types: ['Files']}});
  });
  expect(await screen.findByText('outline.txt')).toBeTruthy();

  // 2. Paste an image screenshot into textarea
  const pastedImg = new File(['png-bytes'], 'mood.png', {type: 'image/png'});
  await act(async () => {
    fireEvent.paste(textbox, {clipboardData: {files: [pastedImg]}});
  });
  expect(await screen.findByText('mood.png')).toBeTruthy();
  expect(screen.getByText('640×360')).toBeTruthy();

  // 3. Pick a folder containing both .md and .pdf (both kept!)
  const folderInput = screen.getByLabelText('选择附件文件夹');
  const mdFile = new File(['# 分集大纲'], 'ep01.md', {type: 'text/markdown'});
  Object.defineProperty(mdFile, 'webkitRelativePath', {value: 'novel/ep01.md', configurable: true});
  const pdfFile = new File(['%PDF-1.4'], 'brief.pdf', {type: 'application/pdf'});
  Object.defineProperty(pdfFile, 'webkitRelativePath', {value: 'novel/brief.pdf', configurable: true});
  await act(async () => {
    fireEvent.change(folderInput, {target: {files: [mdFile, pdfFile]}});
  });
  expect(await screen.findByText('novel/ep01.md')).toBeTruthy();
  expect(await screen.findByText('novel/brief.pdf')).toBeTruthy();

  // 4. Send without typing extra prompt -> sends default instruction + strict multimodal attachment payload
  const sendBtn = screen.getByRole('button', {name: '发送给导演'});
  expect((sendBtn as HTMLButtonElement).disabled).toBe(false);
  await act(async () => {
    fireEvent.click(sendBtn);
  });

  expect(onAssist).toHaveBeenCalledTimes(1);
  const [sentPrompt, sentContext] = onAssist.mock.calls[0];
  expect(sentPrompt).toContain('参考资料');
  expect(sentContext.attachments).toEqual([
    {name: 'outline.txt', kind: 'text', content: '内容:outline.txt', media_type: 'text/plain', data: '', truncated: false},
    {name: 'mood.png', kind: 'image', content: '', media_type: 'image/png', data: 'iVBORw0KGgo=', truncated: false},
    {name: 'novel/ep01.md', kind: 'text', content: '内容:ep01.md', media_type: 'text/plain', data: '', truncated: false},
    {name: 'novel/brief.pdf', kind: 'file', content: '[文件附件] novel/brief.pdf', media_type: 'application/pdf', data: '', truncated: false},
  ]);

  expect(screen.queryByLabelText('已选附件')).toBeNull();
  expect(await screen.findByText('已吸收图文参考')).toBeTruthy();
});

it('allows removing an attachment before sending', async () => {
  const onParseAttachments = vi.fn().mockResolvedValue({
    attachments: [{
      name: 'notes.txt',
      kind: 'text',
      content: '角色设定',
      media_type: 'text/plain',
      data: '',
      width: 0,
      height: 0,
      char_count: 4,
      original_chars: 4,
      truncated: false,
      size_bytes: 12,
    }],
    skipped: [],
  });

  render(<DocumentWorkbenchSurface
    model={{documents: [{id: '01_screenplay.md', title: '剧本', body: '# 初稿'}]}}
    drafts={{}} onDraftChange={vi.fn()} manifestVersion={1} role="director"
    onAssist={vi.fn().mockResolvedValue('ok')} onParseAttachments={onParseAttachments} onSave={vi.fn()}/>);

  const fileInput = screen.getByLabelText('选择附件文件');
  const file = new File(['角色设定'], 'notes.txt', {type: 'text/plain'});
  await act(async () => {
    fireEvent.change(fileInput, {target: {files: [file]}});
  });
  expect(await screen.findByText('notes.txt')).toBeTruthy();

  fireEvent.click(screen.getByRole('button', {name: '移除附件 notes.txt'}));
  expect(screen.queryByText('notes.txt')).toBeNull();
  expect((screen.getByRole('button', {name: '发送给导演'}) as HTMLButtonElement).disabled).toBe(true);
});
