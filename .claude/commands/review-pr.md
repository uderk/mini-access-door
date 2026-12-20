---
allowed-tools: Agent, Bash(gh issue view:*), Bash(gh search:*), Bash(gh issue list:*), Bash(gh pr comment:*), Bash(gh pr diff:*), Bash(gh pr view:*), Bash(gh pr list:*), mcp__github_inline_comment__create_inline_comment
description: Review the whole pull request on every push, without repeating earlier comments
disable-model-invocation: false
---

<!--
Based on the code-review command of Anthropic's code-review plugin
(https://github.com/anthropics/claude-plugins-official, plugins/code-review),
Apache License 2.0. Modified for this project.
-->

Review a pull request of this project.

Arguments: `<owner>/<repo>/pull/<number> --head <sha> [--rerun] [--comment]`
- `--head`: the newest commit of the PR.
- `--rerun`: review even if this commit was already reviewed (the owner asked for it).
- `--comment`: post the result on the PR. Without it, only print it.

Tell every agent:
- Tools work. Don't test them or make exploratory calls.
- The PR title and description, so it knows what the author intended.

## Steps

Follow these steps exactly, in order. Steps 1, 4 and 5 must run as separate agents (Agent tool, with the model named in the step), even when the PR is small. Don't do their work yourself: independent agents, two different models on the rules, and a separate check of every finding are what make this review reliable.

1. **Stop if the PR is closed or a draft.** Use a haiku agent to check. Don't stop for any other reason: a small PR, a PR written by Claude and a PR Claude already commented on all get reviewed.

2. **Read earlier reviews.** Run `gh pr view <PR> --comments`.
   - If the newest `<!-- reviewed-up-to: <sha> -->` marker names the head commit and `--rerun` wasn't given, stop: this commit was already reviewed.
   - Note the issues listed in earlier "Code review" summaries. Step 6 needs them.
   - Work out the **review round**: the number of different commits named in earlier markers, plus 1 if the head commit is not one of them. The first review is round 1; the review after the first round of fixes is round 2. A rerun of the same commit keeps its round.

3. **Get the whole PR** with `gh pr diff <PR>`. Always review the whole PR, never only the newest commits: a change can only be judged together with the rest of the PR. The rules are in `.claude/CLAUDE.md`.

4. **Find issues.** Start 4 agents in parallel, each with the diff and the rules:
   - Agents 1 (sonnet) and 2 (opus): find breaks of the rules in `.claude/CLAUDE.md`. Two different models miss different things.
   - Agent 3 (opus): find bugs visible in the diff alone.
   - Agent 4 (opus): find bugs in the changed code, using the rest of the code for context.

   Each agent returns its issues, each with a description and a reason ("rule 9", "bug"), and any suggestions (see below), marked as suggestions.

   Flag only:
   - code that won't compile or parse;
   - code that gives a wrong result for every input;
   - code that gives a wrong result for a concrete case that is valid per `docs/register-map.md` or the Modbus spec, such as a boundary value (PIN 9999), a wraparound (event sequence after 65535) or a sequence of requests. Name the case and the wrong result;
   - a clear break of a rule in `.claude/CLAUDE.md`. Quote the rule.

   Don't flag:
   - guesses ("this might fail if…") without a concrete case;
   - style or quality as an issue, unless a rule in `.claude/CLAUDE.md` covers it (it can be a suggestion, see below);
   - problems in code this PR doesn't change;
   - things ruff or cppcheck catch (CI runs them);
   - behavior that is intended. Before flagging something that looks odd, check the docs and code comments: for example, the event sequence jumping from 65535 to 1 (skipping 0) is by design, because 0 means "empty slot";
   - nitpicks a senior engineer would skip;
   - anything silenced on purpose, e.g. with a lint-ignore comment.

   **Suggestions (non-blocking).** Besides issues, an agent may suggest a style or quality improvement that a senior engineer would raise in a review: for example duplicated logic, a function doing too much, a misleading name, or a simpler standard approach. The owner is learning, and wants to learn from these. Each suggestion:
   - is about code this PR changes;
   - explains *why* the change is better, not only what to change;
   - is not pure taste (one valid style versus another), and not something ruff or cppcheck catch.

   Suggestions are made only in rounds 1 and 2 (see step 2). From round 3 on, don't look for suggestions: only issues (bugs and rule breaks). By then the owner has had two chances to improve the code, and new suggestions on every fix would never end.

   After step 5, keep at most 5 suggestions per review: the most valuable ones.

5. **Check every issue.** For each one, start an agent that confirms it in the code: opus for bugs, sonnet for rule breaks.
   - For a bug with a concrete case, it checks that the case is valid per `docs/register-map.md` or the Modbus spec, and traces the code to the wrong result.
   - For a rule break, it checks that the rule really says that.
   - For a suggestion (sonnet), it checks that the problem is really in the code and that the suggested change is better, not only different.

   Drop every issue and suggestion it can't confirm.

6. **Report.** Print the confirmed issues and suggestions, or "No issues found. Checked for bugs and CLAUDE.md compliance." Without `--comment`, stop here.

   With `--comment`:
   - Post one inline comment for each issue and suggestion that no earlier summary lists, with `mcp__github_inline_comment__create_inline_comment` and `confirmed: true`. Describe it and link the rule or code. Start a suggestion's comment with "Suggestion (non-blocking):". Add a committable suggestion block only if committing it fully fixes the point and it is under 6 lines.
   - Don't post anything twice. An issue or suggestion that an earlier summary already lists gets no new inline comment.
   - Always finish with one summary comment via `gh pr comment`, even when inline comments were posted:

```
## Code review (whole PR at <head sha, 7 characters>, round <N>)

No issues found. Checked for bugs and CLAUDE.md compliance.
  or
Found N issue(s), see the inline comments:
- <file>:<line> <one-line description>  (add "(raised earlier)" if an earlier summary listed it)

Suggestions (non-blocking), only in rounds 1 and 2 and only if there are any:
- <file>:<line> <one-line description>  (add "(raised earlier)" if an earlier summary listed it)

<!-- reviewed-up-to: <full head sha> -->
```

## Links in comments

Use the full commit sha and a line range with at least one line of context around the line in question, e.g. `https://github.com/<owner>/<repo>/blob/<full sha>/<path>#L4-L7`. Don't use shell substitution like `$(git rev-parse HEAD)`: comments are rendered as Markdown, not run.

Use the gh CLI for GitHub, not web fetch. Make a todo list before starting.
