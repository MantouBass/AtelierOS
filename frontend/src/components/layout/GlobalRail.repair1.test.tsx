import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {parse, type Rule} from 'postcss';
import {cleanup,fireEvent,render,screen,within} from '@testing-library/react';
import {afterEach,expect,it,vi} from 'vitest';
import {THEME_PRESETS} from '@/lib/themePresets';
import {GLOBAL_NAV_ITEMS} from './GlobalSidebar';
import GlobalTopBar from './GlobalTopBar';

vi.mock('@/components/modules/studio-plugins/studioPluginApi', () => ({
  studioApi: {
    comfyuiStatus: vi.fn().mockResolvedValue({online: false, url: '', comfy_root: '', can_control: false}),
    telemetry: vi.fn().mockResolvedValue(null),
  },
}));

// The official runner's cwd is frontend; Vite rewrites import.meta.url in tests.
const sheet=parse(readFileSync(resolve('src/app/globals.css'),'utf8'));
const rules:Array<{selector:string;width:string;important:boolean;order:number}>=[];
sheet.walkDecls('width',decl=>{
  if(decl.parent?.type!=='rule')return;
  const rule=decl.parent as Rule;
  for(const selector of rule.selectors){
    if(!/\.(global-icon-rail|studio-sidebar)(?![\w-])/.test(selector))continue;
    // The actual competing width rules are unlayered and unconditional. Fail
    // explicitly if that changes instead of silently evaluating another cascade.
    expect(rule.parent?.type).toBe('root');
    expect(selector).toMatch(/^[\w.#\s-]+$/);
    rules.push({selector,width:decl.value,important:!!decl.important,order:rules.length});
  }
});
function widthFor(rail:Element){
  const candidates=rules.filter(rule=>{
    const parts=rule.selector.trim().split(/\s+/);
    if(parts.length===1)return rail.matches(parts[0]);
    expect(parts).toHaveLength(2);
    expect(parts[0]).toMatch(/^html(?:\.[\w-]+)*$/);
    // Read the live ancestor class list: happy-dom caches descendant matches
    // across root class changes. Only the static leaf is delegated to matches.
    return parts[0].split('.').slice(1).every(name=>document.documentElement.classList.contains(name))&&rail.matches(parts[1]);
  }).map(rule=>({
    ...rule,
    rank:[Number(rule.important),(rule.selector.match(/#/g)||[]).length,
      (rule.selector.match(/\./g)||[]).length,
      rule.selector.split(/\s+/).filter(part=>/^[a-z]/i.test(part)).length,rule.order],
  }));
  candidates.sort((a,b)=>{
    for(let i=0;i<a.rank.length;i++)if(a.rank[i]!==b.rank[i])return a.rank[i]-b.rank[i];
    return 0;
  });
  return candidates.at(-1);
}
const originalClass=document.documentElement.className;
afterEach(()=>{cleanup();document.documentElement.className=originalClass;localStorage.clear();});
it.each(THEME_PRESETS.flatMap(theme=>[16,20,24].map(rootSize=>({theme,rootSize}))))(
  'resolves actual competing CSS width in $theme at root $rootSize without px regression',
  ({theme,rootSize})=>{
    document.documentElement.className=theme;
    const rail=document.createElement('aside');
    rail.className='global-icon-rail studio-sidebar';
    expect(rules.some(rule=>rule.selector==='html.studio-dark .studio-sidebar'&&rule.width==='200px')).toBe(true);
    expect(widthFor(rail)?.width).toBe('3.875rem');
    expect(parseFloat(widthFor(rail)!.width)*rootSize).toBe(62*rootSize/16);
  });
it('keeps one top navigation, its measured highlight and the draft across all five themes',()=>{
  localStorage.setItem('script_toolbox_sidebar_compact','false');
  const view=render(<><GlobalTopBar activeTab="plugins" onTabChange={vi.fn()}/><input aria-label="合成草稿" defaultValue="before"/></>);
  const nav=screen.getByRole('navigation',{name:'全局功能'}),field=screen.getByLabelText('合成草稿');
  const active=within(nav).getByRole('button',{name:'工坊中心'});
  expect(within(nav).getAllByRole('button')).toHaveLength(5);
  const pill=nav.firstElementChild as HTMLElement;
  expect(pill).toHaveClass('ap-nav-pill');
  const bounds=vi.spyOn(active,'getBoundingClientRect');
  fireEvent.change(field,{target:{value:'keep this draft'}});
  for(const [i,theme] of [...THEME_PRESETS,'deep-violet'].entries()){
    document.documentElement.className=theme+' no-motion';
    bounds.mockReturnValue(new DOMRect(10+i,5,60+i,30));
    fireEvent.resize(window);
    expect(screen.getByRole('navigation',{name:'全局功能'})).toBe(nav);
    for(const item of GLOBAL_NAV_ITEMS)expect(within(nav).getByRole('button',{name:item.label})).toBeInTheDocument();
    expect(nav.querySelector('[aria-current="page"]')).toBe(active);
    expect(pill.style.width).toBe(`${60+i}px`);
    expect(screen.getByLabelText('合成草稿')).toBe(field);expect(field).toHaveValue('keep this draft');
    expect(localStorage.getItem('script_toolbox_sidebar_compact')).toBe('false');
  }
  const lastWidth=pill.style.width;
  bounds.mockReturnValue(new DOMRect());
  fireEvent.resize(window);
  expect(pill.style.width).toBe(lastWidth);
  expect(widthFor(document.createElement('aside'))).toBeUndefined();
  view.unmount();
});
