import { readFile, writeFile } from 'node:fs/promises';
import { metrics, themes } from './design.mjs';

const path = new URL('./app.css', import.meta.url);
const source = await readFile(path, 'utf8');
const start = '/* Generated from design.mjs. Run node mobile/sync-design.mjs. */';
const end = '/* End shared design tokens. */';
const startIndex = source.indexOf(start);
const endIndex = source.indexOf(end);
if (startIndex < 0 || endIndex < startIndex) throw new Error('Shared design token markers are missing');

function properties(tokens, indent) {
  return Object.entries(tokens).map(([name, value]) => {
    const cssName = name.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`);
    return `${indent}--${cssName}: ${value};`;
  }).join('\n');
}

const root = {
  ...themes.dark,
  control: `${metrics.control}px`,
  button: `${metrics.button / 16}rem`,
  buttonSmall: `${metrics.buttonSmall / 16}rem`,
  buttonRadius: `${metrics.buttonRadius / 16}rem`,
  radiusSm: `${metrics.radiusSm / 16}rem`,
  radius: `${metrics.radius / 16}rem`,
  controlPadding: `${metrics.controlPadding / 16}rem`,
  signal: `${metrics.signal / 16}rem`,
};
const light = Object.fromEntries(Object.entries(themes.light).filter(([token, value]) => themes.dark[token] !== value));
const generated = [
  start,
  ':root {',
  '  color-scheme: dark;',
  properties(root, '  '),
  '}',
  '',
  '@media (prefers-color-scheme: light) {',
  '  :root {',
  '    color-scheme: light;',
  properties(light, '    '),
  '  }',
  '}',
  end,
].join('\n');
const next = source.slice(0, startIndex) + generated + source.slice(endIndex + end.length);
if (source !== next) {
  if (process.argv.includes('--check')) throw new Error('Run node mobile/sync-design.mjs to update app.css');
  await writeFile(path, next);
}
