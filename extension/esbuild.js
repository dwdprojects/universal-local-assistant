/**
 * Production bundler untuk Universal Local Coding Assistant VS Code Extension.
 * Menggabungkan seluruh TypeScript + dependensi runtime (axios, dll.) ke 1 file
 * `dist/extension.js` agar ukuran .vsix kecil (~10x lebih kecil) & aktivasi jauh lebih cepat.
 */
const esbuild = require('esbuild');

const production = process.argv.includes('--production');
const watch = process.argv.includes('--watch');

async function main() {
  const ctx = await esbuild.context({
    entryPoints: ['src/extension.ts'],
    bundle: true,
    format: 'cjs',
    minify: production,
    sourcemap: !production,
    sourcesContent: false,
    platform: 'node',
    target: 'node20',
    outfile: 'dist/extension.js',
    external: ['vscode'],
    logLevel: 'info',
  });

  if (watch) {
    await ctx.watch();
    console.log('[esbuild] Watching for changes...');
  } else {
    await ctx.rebuild();
    await ctx.dispose();
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
