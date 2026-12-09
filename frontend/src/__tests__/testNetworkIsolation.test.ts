import axios from 'axios';
import {expect,it} from 'vitest';

it('blocks unstubbed fetch and axios requests before they can reach any service',async()=>{
  await expect(fetch('http://local.invalid/should-never-connect')).rejects.toThrow('Network disabled');
  await expect(axios.get('http://local.invalid/should-never-connect')).rejects.toThrow('Network disabled');
});
