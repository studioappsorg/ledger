// Builds the web app into dist/, which the LedgerStudio server serves.
//   node scripts/build.mjs           production build (minified)
//   node scripts/build.mjs --watch   rebuild on change; run `ledgerstudio serve` alongside
//   --with-parent                    (used by the server's dev watcher) stop when the server stops
import { build, context } from 'esbuild';
import { watch as watchFile } from 'node:fs';
import { copyFile, mkdir } from 'node:fs/promises';

const watch = process.argv.includes('--watch');
const options = {
  entryPoints: ['src/main.tsx'],
  bundle: true,
  format: 'esm',
  target: 'es2022',
  outfile: 'dist/app.js',
  jsx: 'automatic',
  jsxImportSource: 'preact',
  sourcemap: true,
  minify: !watch,
  logLevel: 'info',
};

const STATIC = [['index.html', 'dist/index.html'], ['src/styles.css', 'dist/styles.css']];

await mkdir('dist', { recursive: true });
for (const [from, to] of STATIC) await copyFile(from, to);
if (watch) {
  if (process.argv.includes('--with-parent')) {
    // The server holds our stdin open; when it exits, however it exits, stdin closes.
    process.stdin.on('end', () => process.exit(0)).on('close', () => process.exit(0)).resume();
  }
  await (await context(options)).watch();
  // esbuild only watches the code, so copy the page and styles again whenever they change.
  for (const [from, to] of STATIC) {
    watchFile(from, () => copyFile(from, to).then(() => console.log(`[watch] copied ${from}`)).catch(() => {}));
  }
} else {
  await build(options);
}
