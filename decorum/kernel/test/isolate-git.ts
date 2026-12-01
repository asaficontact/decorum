// Importing this module gives the test process a private, empty global git config, removed when the process exits.
// The runtime's prepareGit adds `safe.directory = *` to the global config on every trial (src/workspace.ts), and the
// suite must not grow the developer's ~/.gitconfig. Scratch repositories commit with `-c user.name=... -c
// user.email=...` (test/helpers.ts), so they need nothing from the global config.

import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const dir = mkdtempSync(join(tmpdir(), "decorum-test-git-"));
const file = join(dir, "gitconfig");
writeFileSync(file, "");
process.env.GIT_CONFIG_GLOBAL = file;
process.on("exit", () => rmSync(dir, { recursive: true, force: true }));
