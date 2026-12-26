import { spawnSync } from "node:child_process";
import { cp, mkdir, mkdtemp, readFile, rename, rm, writeFile } from "node:fs/promises";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { build, transform } from "esbuild";

const read = path => readFile(path, "utf8");
const locales = 'export { default as en } from "./en.js"; export { default as zhCN } from "./zh-CN.js";';
const options = { minify: true, charset: "utf8", legalComments: "none" };

async function compile() {
  const bundle = await build({
    ...options,
    entryPoints: ["src/app.ts"],
    bundle: true,
    write: false,
    format: "iife",
    platform: "browser",
    target: "es2022",
    plugins: [{
      name: "panel-locales",
      setup(builder) {
        builder.onLoad({ filter: /[\\/]zod[\\/]v4[\\/]locales[\\/]index\.js$/ },
          () => ({ contents: locales }));
      },
    }],
  });
  const css = await transform(await read("src/app.css"), { ...options, loader: "css" });
  return [bundle.outputFiles[0].text, css.code];
}

// Some Windows sandboxes deny the named pipes used by esbuild's JS service.
// The same binary can run with inherited stdio and regular output files.
async function compileWithFiles(dir) {
  const require = createRequire(import.meta.url);
  const binary = require.resolve(`@esbuild/win32-${process.arch}/esbuild.exe`);
  function run(source, out, ...flags) {
    const result = spawnSync(binary, [source, "--minify", "--charset=utf8", "--legal-comments=none",
      `--outfile=${dir}/${out}`, ...flags], { stdio: "inherit" });
    if (result.error) throw result.error;
    if (result.status !== 0) throw new Error(`esbuild failed for ${source}`);
  }
  await cp("node_modules/zod", `${dir}/zod`, {
    recursive: true, filter: path => !/\.(?:ts|cts|cjs|map)$/.test(path),
  });
  await writeFile(`${dir}/zod/v4/locales/index.js`, locales);
  run("src/app.ts", "app.js", "--bundle", "--format=iife", "--platform=browser",
    "--target=es2022", `--alias:zod=${dir}/zod`);
  run("src/app.css", "app.css");
  return Promise.all([read(`${dir}/app.js`), read(`${dir}/app.css`)]);
}

await mkdir("../dist", { recursive: true });
const temp = await mkdtemp(resolve("../dist/.panel-"));
try {
  const [js, css] = await compile().catch(error => {
    if (process.platform !== "win32" || error.code !== "EPERM") throw error;
    return compileWithFiles(temp);
  });
  const [template, logo] = await Promise.all([read("src/panel.html"), read("../plugin/assets/logo.svg")]);
  if (/<\/script/i.test(js)) throw new Error("Unexpected closing script tag in the bundle");
  const shell = template
    .replace("<!-- logo -->", () => logo.trim().replace(' xmlns="http://www.w3.org/2000/svg"', ""))
    .replace("<!-- styles -->", () => `<style>${css}</style>`);
  // Keep the SDK's inert schema IDs, IPv6 template and example domain intact
  // at runtime, using JS slash escapes so the HTML contains no HTTP URLs.
  const inert = /["'](?:https:\/\/json-schema\.org\/draft\/2020-12\/schema|http:\/\/json-schema\.org\/draft-0[47]\/schema#)["']|`http:\/\/\[\$\{[\w$]+\}\]`|`https:\/\/\*\.example\.com`/g;
  const external = /<(?:script\b[^>]*\bsrc|link\b[^>]*\bhref)\s*=/i;
  const script = js.replace(inert, literal => literal.replace("://", ":\\/\\/"));
  const html = shell.replace("<!-- app -->", () => `<script>${script}</script>`);
  if (external.test(html) || /@import\b|url\s*\(/i.test(css) ||
      /https?:\/\//i.test(html)) {
    throw new Error("External reference in panel bundle");
  }
  const bytes = Buffer.byteLength(html);
  if (bytes >= 400_000 || !html.includes("<script>") || !html.includes("<style>")) {
    throw new Error(`Expected a self-contained panel below 400,000 bytes (got ${bytes} bytes)`);
  }
  await writeFile(`${temp}/panel.html`, html);
  await rename(`${temp}/panel.html`, "../dist/panel.html");
  console.log(`dist/panel.html  ${bytes} bytes`);
} finally {
  await rm(temp, { recursive: true, force: true });
}
