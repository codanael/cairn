// OpenCode adapter (EXPERIMENTAL: written against the V1 plugin object form,
// which OpenCode documents as supported in 1.18.x; not yet run in CI).
//
// All logic lives in .factory/bin. This plugin only:
//   - marks the session as an agent (FACTORY_AGENT=1, inherited by shell tools)
//   - refuses file edits on protected paths before the tool runs
//
// OpenCode has no blocking "stop" hook, so red checks are caught by the
// harness-neutral layers instead: the pre-push git hook and CI.
import { spawnSync } from "node:child_process";
import { join } from "node:path";

const EDIT_TOOLS = new Set(["edit", "write", "multiedit", "patch", "apply_patch"]);

// Paths a tool call wants to write. Patch tools carry them inside the patch text.
function targetPaths(args) {
  const paths = [args.filePath, args.path].filter((p) => typeof p === "string");
  const text = args.patchText ?? args.patch ?? args.input;
  if (typeof text === "string") {
    for (const m of text.matchAll(/^\*\*\* (?:Add|Update|Delete) File: (.+)$/gm)) paths.push(m[1].trim());
    for (const m of text.matchAll(/^\*\*\* Move to: (.+)$/gm)) paths.push(m[1].trim());
  }
  return paths;
}

export const FactoryGuard = async ({ directory }) => {
  process.env.FACTORY_AGENT = "1";
  const guard = join(directory, ".factory", "bin", "guard-paths");

  return {
    "tool.execute.before": async (input, output) => {
      if (!EDIT_TOOLS.has(input.tool)) return;
      const paths = targetPaths(output?.args ?? {});
      if (paths.length === 0) return;
      const res = spawnSync(guard, paths, { cwd: directory, encoding: "utf8" });
      if (res.status !== 0) {
        throw new Error(res.stderr || res.error?.message || "factory: protected path");
      }
    },
  };
};
