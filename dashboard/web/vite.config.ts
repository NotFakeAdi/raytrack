import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { createHash } from "node:crypto";
import { readFileSync, readdirSync, statSync, existsSync, writeFileSync } from "node:fs";
import { join, relative, sep, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const WEB = dirname(fileURLToPath(import.meta.url));
const SOURCE_FILES = ["index.html", "package.json", "tsconfig.json", "vite.config.ts"];

// THE SOURCE HASH -- byte for byte `dashboard/build_info.source_hash`: every
// file under src/ plus SOURCE_FILES, sorted by POSIX path, each as
// `path NUL content NUL` with CRLF folded to LF. The backend hashes the
// deployed source the same way and says whether the served bundle was built
// from it (owner, 2026-10-24: the live interface looked unchanged while the
// release notes said otherwise). A test holds the two together.
function walk(dir: string, out: string[]) {
  for (const f of readdirSync(dir)) {
    const full = join(dir, f);
    if (statSync(full).isDirectory()) walk(full, out);
    else out.push(relative(WEB, full).split(sep).join("/"));
  }
}

function sourceHash(): string {
  const paths: string[] = [];
  walk(join(WEB, "src"), paths);
  for (const f of SOURCE_FILES) if (existsSync(join(WEB, f))) paths.push(f);
  // Code-unit order; the paths are ASCII, so Python's sort agrees.
  paths.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  const h = createHash("sha256");
  for (const rel of paths) {
    const body = Buffer.from(readFileSync(join(WEB, rel)).toString("latin1")
      .split("\r\n").join("\n"), "latin1");
    h.update(Buffer.concat([Buffer.from(rel, "utf8"), Buffer.from([0]), body,
                            Buffer.from([0])]));
  }
  return h.digest("hex");
}

/** The release the source tree names (changelog.py's top version) -- what
 *  the bundle was built FOR; the backend says what it runs. */
function releaseNamed(): string | null {
  try {
    const m = readFileSync(join(WEB, "..", "..", "changelog.py"), "utf8")
      .match(/"version":\s*"([^"]+)"/);
    return m ? m[1] : null;
  } catch {
    return null;
  }
}

const SRC_HASH = sourceHash();
const RELEASE = releaseNamed();

/** dist/build.json: the record `build_info.bundle_record` reads. Written
 *  after the bundle, with the entry chunk's hashed name -- the id a person
 *  can match against the page's own <script>. */
function raytrackBuildInfo(): Plugin {
  let entry: string | null = null;
  return {
    name: "raytrack-build-info",
    apply: "build",
    generateBundle(_opts, bundle) {
      for (const f of Object.values(bundle)) {
        if (f.type === "chunk" && f.isEntry) entry = f.fileName;
      }
    },
    writeBundle(opts) {
      const out = opts.dir ?? join(WEB, "dist");
      writeFileSync(join(out, "build.json"), JSON.stringify({
        entry, src_hash: SRC_HASH, release: RELEASE,
        built_at: Math.floor(Date.now() / 1000),
      }, null, 2) + "\n");
    },
  };
}

// The browser talks to FastAPI and to nothing else. In development that means
// proxying /admin/api to the bot rather than pointing the app at a database --
// there is deliberately no path by which this frontend could reach Postgres.
export default defineConfig({
  // The app is served from /admin, not from the site root.
  //
  // Without this, Vite writes absolute asset URLs like /assets/index-XXX.js.
  // The bot only serves files under /admin, so both the script and the
  // stylesheet 404 and the page loads as a blank white screen with a correct
  // title -- the HTML arrives, nothing boots, and the console is the only
  // place that says why.
  base: "/admin/",
  plugins: [react(), raytrackBuildInfo()],
  // What THIS bundle was built from, so the page can tell a tab running an
  // old bundle from a server running old source (the Health page's Build).
  define: {
    __RAYTRACK_SRC_HASH__: JSON.stringify(SRC_HASH.slice(0, 12)),
    __RAYTRACK_RELEASE__: JSON.stringify(RELEASE),
  },
  build: { outDir: "dist", sourcemap: false },
  server: {
    port: 5173,
    proxy: {
      "/admin/api": {
        target: process.env.RAYTRACK_API ?? "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
