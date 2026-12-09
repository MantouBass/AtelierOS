import {memo, type ReactNode} from 'react';

type MarkdownBlock =
  | {kind: 'heading'; level: number; text: string}
  | {kind: 'list' | 'quote' | 'paragraph'; lines: string[]};

const HEADINGS = ['h3', 'h4', 'h5'] as const;
const HEADING_STYLES = ['text-lg font-semibold', 'text-base font-semibold', 'text-sm font-medium'];
const INLINE_PATTERN = /\\([\\*\x60])|(\x60+)([^\x60\n]+)\2(?!\x60)|\*\*((?:\\.|[^\x60*\\\n]|\x60[^\x60\n]+\x60|\*(?!\*))+)\*\*/g;
const META_STYLE = 'min-w-0 break-words border border-glass-border bg-elevated px-2 py-0.5 font-mono text-[11px] text-text-secondary';

export function readInlineMarkdown(text: string): ReactNode[] {
  const parts: ReactNode[] = [];
  let end = 0;
  for (const match of text.matchAll(INLINE_PATTERN)) {
    if (match.index > end) parts.push(text.slice(end, match.index));
    const [token, escaped, , code, bold] = match;
    if (escaped) parts.push(escaped);
    else if (code) parts.push(<code key={match.index}
      className="rounded bg-elevated px-1 py-0.5 font-mono text-[.92em] text-foreground">{code}</code>);
    else if (bold) parts.push(<strong key={match.index} className="font-semibold">{readInlineMarkdown(bold)}</strong>);
    end = match.index + token.length;
  }
  if (end < text.length) parts.push(text.slice(end));
  return parts;
}

function markdownBlocks(text: string): MarkdownBlock[] {
  const blocks: MarkdownBlock[] = [];
  let current: MarkdownBlock | undefined;
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) {
      current = undefined;
      continue;
    }
    const heading = /^(#{1,3})[ \t]+(.+)$/.exec(line);
    if (heading) {
      blocks.push({kind: 'heading', level: heading[1].length - 1, text: heading[2]});
      current = undefined;
      continue;
    }
    const bullet = /^\s*-[ \t]+(.+)$/.exec(line);
    const quote = /^\s*> ?(.*)$/.exec(line);
    const kind = bullet ? 'list' : quote ? 'quote' : 'paragraph';
    const body = bullet?.[1] ?? quote?.[1] ?? line;
    if (current?.kind === kind) current.lines.push(body);
    else {
      current = {kind, lines: [body]};
      blocks.push(current);
    }
  }
  return blocks;
}

function renderMarkdownBlocks(blocks: MarkdownBlock[]) {
  return blocks.map((block, index) => {
    if (block.kind === 'heading') {
      const Heading = HEADINGS[block.level];
      return <Heading key={index} className={HEADING_STYLES[block.level]}>{readInlineMarkdown(block.text)}</Heading>;
    }
    if (block.kind === 'list') return <ul key={index} className="list-disc space-y-1 pl-5">
      {block.lines.map((line, lineIndex) => <li key={lineIndex}>{readInlineMarkdown(line)}</li>)}
    </ul>;
    const body = readInlineMarkdown(block.lines.join('\n'));
    if (block.kind === 'quote') return <blockquote key={index}
      className="whitespace-pre-wrap rounded-r-lg border-l-2 border-primary/40 bg-surface-inset px-3 py-2 text-text-secondary">{body}</blockquote>;
    return <p key={index} className="whitespace-pre-wrap">{body}</p>;
  });
}

export const StudioMarkdown = memo(function StudioMarkdown({text}: {text: string}) {
  return <div className="min-w-0 space-y-2 break-words">{renderMarkdownBlocks(markdownBlocks(text))}</div>;
});

function DocumentHero({title, metadata, edit}: {title: ReactNode; metadata: string[]; edit?: ReactNode}) {
  return <header className="px-well mb-3 flex flex-wrap items-start justify-between gap-3 p-4">
    <div className="min-w-0 flex-1">
      <h3 className="mb-1.5 break-words text-lg font-bold text-primary">{title}</h3>
      <ul aria-label="文档元信息" className="flex flex-wrap gap-1.5">
        {metadata.map((entry, index) => <li key={index} className={META_STYLE}>{readInlineMarkdown(entry)}</li>)}
      </ul>
    </div>
    {edit}
  </header>;
}

function MarkdownDocument({id, title, text, edit}: {
  id: string; title: string; text: string; edit?: ReactNode;
}) {
  const blocks = markdownBlocks(text);
  const lead = blocks[0];
  const hasTitle = lead?.kind === 'heading' && lead.level === 0;
  const metadata = ['Markdown', id];
  let contentStart = hasTitle ? 1 : 0;
  const leadList = blocks[contentStart];
  if (leadList?.kind === 'list') {
    const details = leadList.lines.filter(line => /^.{1,32}[:：]\s*\S.{0,72}$/.test(line));
    if (details.length && details.length === leadList.lines.length) {
      metadata.push(...details.slice(0, 6));
      leadList.lines = leadList.lines.slice(6);
      if (!leadList.lines.length) contentStart += 1;
    }
  }
  return <div className="space-y-3 break-words text-[13px] leading-relaxed text-foreground">
    <DocumentHero title={hasTitle ? readInlineMarkdown(lead.text) : title} metadata={metadata} edit={edit}/>
    {renderMarkdownBlocks(blocks.slice(contentStart))}
  </div>;
}

function summaryFields(data: unknown) {
  const fields: {label: string; value: string; full?: boolean; category?: 'structure' | 'cover'}[] = [];
  const maxFields = 32;
  const categoryOf = (label: string) => /(?:^|\.)(?:cover(?:_art|_prompt)?)(?:\.|_|$)/i.test(label) ? 'cover'
    : /(?:^|\.)(?:lyrics|structure|sequences)(?:\.|_|$)/i.test(label) ? 'structure' : undefined;
  const visit = (value: unknown, label: string, depth: number) => {
    if (fields.length >= maxFields) return;
    if (Array.isArray(value)) {
      fields.push({label: label || '条目', value: value.length + ' 项', category: categoryOf(label)});
    } else if (value !== null && typeof value === 'object') {
      const entries = Object.entries(value);
      if (entries.length > 0 && depth < 3) {
        for (const [key, child] of entries) {
          if (fields.length >= maxFields) break;
          visit(child, label ? label + '.' + key : key, depth + 1);
        }
      } else fields.push({label: label || '配置', value: entries.length + ' 个字段'});
    } else {
      const text = String(value);
      const category = categoryOf(label);
      const full = !category && (text.length > 96 || /(?:^|\.)(?:style|style_prompt|prompt)$/i.test(label));
      const limit = full ? 480 : 160;
      const preview = Array.from(text.slice(0, limit * 2)).slice(0, limit).join('');
      fields.push({label: label || '值', value: preview.length < text.length ? preview + '…' : text,
        full, category});
    }
  };
  visit(data, '', 0);
  const structure = fields.find(field => field.category === 'structure');
  const cover = fields.find(field => field.category === 'cover');
  const pair = structure && cover ? [structure, cover] : [];
  return [...fields.filter(field => field.full), ...pair, ...fields.filter(field => !field.full && !pair.includes(field))];
}

function StudioDocumentReader({id, title, text, edit}: {id: string; title: string; text: string; edit?: ReactNode}) {
  if (id.toLowerCase().endsWith('.md')) return <MarkdownDocument id={id} title={title} text={text} edit={edit}/>;
  if (id.toLowerCase().endsWith('.json')) {
    try {
      const data: unknown = JSON.parse(text);
      const fields = summaryFields(data);
      const meta = fields.filter(field => /^(?:id|project_id|version|mode|aspect|bpm)$/i.test(field.label)).slice(0, 5);
      return <>
        <DocumentHero title={title} metadata={['JSON', id, ...meta.map(field => field.label + '：' + field.value)]} edit={edit}/>
        <section aria-label="关键配置摘要" className="space-y-2">
          <h4 className="text-sm font-medium text-foreground">关键配置摘要</h4>
          <dl className="grid gap-2.5 sm:grid-cols-2">
            {fields.map(({label, value, full}, index) => <div key={index}
              className={'min-w-0 rounded-[10px] border border-glass-border bg-surface-inset p-3' + (full ? ' sm:col-span-2' : '')}>
              <dt className="break-words text-[11px] font-semibold tracking-wide text-text-muted">{label}</dt>
              <dd className="mt-1 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-foreground">{value}</dd>
            </div>)}
          </dl>
        </section>
      </>;
    } catch {
      // Invalid JSON stays readable so it can still be corrected in the editor.
    }
  }
  return <>
    <DocumentHero title={title} metadata={[id]} edit={edit}/>
    <pre className="whitespace-pre-wrap break-words font-sans text-sm text-foreground">{text}</pre>
  </>;
}

export default memo(StudioDocumentReader);
