# Cut 5: M2 as a separate milestone (folded into M4)

What changes: prompts stay TypeScript functions in `prompts.ts` through M3. The Nunjucks templates are written
once, in M4, for the new design (W4.17), instead of first porting today's prompts byte for byte (M2) and then
rewriting them.

Folded into M4: W2.1 (pinned Nunjucks dependency, lockfile; images rebuild once), W2.2 (template environment),
W2.4 (forum-mode marker line, TP-10, and `test/helpers.ts`/`faux.ts` identifying forum agents by it), W2.5
(template variable comments and the contract test, TP-3). Their tests Q-M2-2 to Q-M2-6 move to M4 where they
still apply to the new templates.

Dropped with the cut: W2.3's byte-identical port of today's prompts and Q-M2-1 (byte equality with the M0
prompt corpus). The corpus (W0.7, `base_forum/runtime/test/prompt-corpus/`) stays as a regression net for M1 and
M3, which must not change prompt text.

No tag `phase1-m2`. M4 starts once M3 is tagged.
