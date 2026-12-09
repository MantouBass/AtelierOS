// @vitest-environment happy-dom
import {expect,it,vi} from 'vitest';
import {providerApi,providerForm} from '@/lib/providerApi';

vi.mock('axios',()=>({default:{
  post:vi.fn().mockResolvedValue({data:{id:'test-provider'}}),
  delete:vi.fn().mockResolvedValue({data:{ok:true}}),
}}));
vi.mock('@/lib/api',()=>({API_URL:'http://local.invalid'}));

it.each([
  ['save',()=>providerApi.save(providerForm())],
  ['remove',()=>providerApi.remove('test-provider','r1')],
] as const)('dispatches creation-metadata-changed after a successful provider %s',async (_operation,write)=>{
  const onChange=vi.fn();
  window.addEventListener('creation-metadata-changed',onChange);
  try{
    await write();
    expect(onChange).toHaveBeenCalledTimes(1);
  }finally{
    window.removeEventListener('creation-metadata-changed',onChange);
  }
});
