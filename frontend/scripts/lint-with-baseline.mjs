import { createHash } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ESLint } from 'eslint';

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repository = path.dirname(frontend);
const baselinePath = path.join(frontend, '.eslint-baseline.json');
const reportPath = path.join(repository, 'work', 'frontend-lint', 'latest.json');
const baselineRef = '20bd1062da04df96bf54ab613baffbf3cfae0ebf';
const extensions = ['.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs', '.mts', '.cts'];
const slash = value => value.split(path.sep).join('/');
const config = await fs.readFile(path.join(frontend, '.eslintrc.json'), 'utf8');
const configHash = createHash('sha256').update(JSON.stringify(JSON.parse(config))).digest('hex');
const eslint = new ESLint({ cwd: frontend, extensions, cache: false });

function identity(file, message, source) {
  return {file, rule: message.ruleId, message: message.message, source: source.split(/\r?\n/)[message.line - 1]?.trim() || ''};
}

const keyOf = row => JSON.stringify([row.file, row.rule, row.message, row.source]);
const git = args => execFileSync('git', args, {cwd: repository, encoding: 'utf8', maxBuffer: 8 * 1024 * 1024});

async function writeBaseline() {
  // Always inspect the agreed historical source. New working-tree warnings
  // cannot enter this baseline through regeneration.
  const files = git(['ls-tree', '-r', '-z', '--name-only', baselineRef, '--', 'frontend/src']).split('\0')
    .filter(file => extensions.includes(path.extname(file)));
  const entries = new Map();
  let historicalErrors = 0;
  for (const file of files) {
    const source = git(['show', `${baselineRef}:${file}`]);
    const relative = file.slice('frontend/'.length);
    const results = await eslint.lintText(source, {filePath: path.join(frontend, relative)});
    for (const result of results) {
      historicalErrors += result.errorCount;
      for (const message of result.messages.filter(item => item.severity === 1)) {
        const row = identity(relative, message, source);
        const key = keyOf(row);
        const previous = entries.get(key);
        if (previous) previous.count += 1;
        else entries.set(key, {...row, count: 1});
      }
    }
  }
  const rows = [...entries.entries()].sort(([left], [right]) => left < right ? -1 : left > right ? 1 : 0).map(([, row]) => row);
  const baseline = {version: 1, baselineRef, configHash, scope: ['src'], historicalErrorsExcluded: historicalErrors, entries: rows};
  await fs.writeFile(baselinePath, JSON.stringify(baseline, null, 2) + '\n');
  console.log(`Recorded ${rows.reduce((total, row) => total + row.count, 0)} historical warnings from ${baselineRef.slice(0, 7)}; ${historicalErrors} historical errors were excluded.`);
}

async function check() {
  const baseline = JSON.parse(await fs.readFile(baselinePath, 'utf8'));
  if (baseline.version !== 1 || baseline.baselineRef !== baselineRef || baseline.configHash !== configHash) {
    throw new Error('The checked-in ESLint baseline does not match the agreed source/configuration. Review the configuration and regenerate explicitly.');
  }
  const remaining = new Map(baseline.entries.map(row => [keyOf(row), row.count]));
  const results = await eslint.lintFiles(['src']);
  const details = [];
  let errors = 0, warnings = 0, inherited = 0, added = 0;
  for (const result of results) {
    const file = slash(path.relative(frontend, result.filePath));
    const source = result.source ?? await fs.readFile(result.filePath, 'utf8');
    for (const message of result.messages) {
      const row = identity(file, message, source);
      let historical = false;
      if (message.severity === 2) errors += 1;
      else {
        warnings += 1;
        const key = keyOf(row);
        const count = remaining.get(key) || 0;
        historical = count > 0;
        if (historical) {remaining.set(key, count - 1); inherited += 1;}
        else added += 1;
      }
      details.push({...row, line: message.line, column: message.column, severity: message.severity, historical});
      if (message.severity === 2 || !historical) {
        console.error(`${file}:${message.line || 1}:${message.column || 1} ${message.severity === 2 ? 'error' : 'new warning'} ${message.message} (${message.ruleId || 'parser'})`);
      }
    }
  }
  await fs.mkdir(path.dirname(reportPath), {recursive: true});
  await fs.writeFile(reportPath, JSON.stringify({baselineRef, configHash, errors, warnings, inheritedWarnings: inherited, newWarnings: added, messages: details}, null, 2) + '\n');
  console.log(`ESLint: ${errors} errors, ${warnings} warnings (${inherited} historical, ${added} new).`);
  console.log(`Warning details: ${slash(path.relative(repository, reportPath))}; historical identities: frontend/.eslint-baseline.json.`);
  if (errors || added) process.exitCode = 1;
}

try {
  if (process.argv.slice(2).length === 1 && process.argv[2] === '--write-baseline') await writeBaseline();
  else if (process.argv.slice(2).length) throw new Error('Usage: lint-with-baseline.mjs [--write-baseline]');
  else await check();
} catch (error) {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
}
