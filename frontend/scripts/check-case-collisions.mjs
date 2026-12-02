// Fails when two files in the same folder differ only by letter case, ignoring
// the extension (e.g. PolicyBuilder.tsx and policyBuilder.ts). On Windows and
// macOS such files resolve to the same import specifier and break the app.
import { readdirSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(fileURLToPath(import.meta.url), "../../..");
const skip = new Set(["node_modules", ".git", "dist", "build", "coverage", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache"]);
const ext = /\.(d\.ts|tsx?|jsx?|mjs|cjs|py|json|css)$/i;
const problems = [];

function walk(dir) {
  const seen = new Map();
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (skip.has(entry.name)) continue;
    const key = entry.name.replace(ext, "").toLowerCase();
    const other = seen.get(key);
    if (other && other !== entry.name.replace(ext, "")) {
      problems.push(`${relative(root, join(dir, other))}* <-> ${relative(root, join(dir, entry.name))}`);
    } else if (!other) {
      seen.set(key, entry.name.replace(ext, ""));
    }
    if (entry.isDirectory()) walk(join(dir, entry.name));
  }
}

walk(root);
if (problems.length) {
  console.error("Files whose names differ only by case (they collide on Windows/macOS):");
  for (const p of problems) console.error(`  ${p}`);
  process.exit(1);
}
console.log("No case-only filename collisions.");
