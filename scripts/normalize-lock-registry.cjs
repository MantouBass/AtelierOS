// Preserve package versions and integrity hashes while removing upstream private download hosts.
const fs = require('node:fs');
const path = require('node:path');
const file = path.join(__dirname, '../frontend/package-lock.json');
const lock = JSON.parse(fs.readFileSync(file, 'utf8'));
let count = 0;
for (const entry of Object.values(lock.packages || {})) {
  if (!entry.resolved) continue;
  const url = new URL(entry.resolved);
  if (url.hostname === 'registry.anpm.alibaba-inc.com') {
    if (!entry.integrity) throw new Error('Refusing to rewrite a tarball without an integrity hash');
    url.hostname = 'registry.npmjs.org';
    entry.resolved = url.toString();
    count++;
  }
}
fs.writeFileSync(file, JSON.stringify(lock, null, 2) + '\n');
console.log(`Normalized ${count} private registry downloads; versions and integrity hashes retained.`);
