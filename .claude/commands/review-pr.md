---
allowed-tools: Bash(gh issue view:*), Bash(gh search:*), Bash(gh issue list:*), Bash(gh pr comment:*), Bash(gh pr diff:*), Bash(gh pr view:*), Bash(gh pr list:*), Bash(git diff:*), Bash(git log:*), mcp__github_inline_comment__create_inline_comment
description: Code review a pull request, every push (only new commits) or in full
disable-model-invocation: false
---

<!--
Based on the code-review command of Anthropic's code-review plugin
(https://github.com/anthropics/claude-plugins-official, plugins/code-review), Apache License 2.0.
Changed for this project:
  - Step 1 no longer stops when Claude has already commented, and no longer skips "trivial" PRs.
    It stops only for closed and draft PRs, so every push gets reviewed.
  - New step 2: without --full, review only the commits since the last review (found through the
    marker in the last review comment); with --full, or when there is no earlier review, review
    the whole PR.
  - Every review ends with a summary comment that carries the marker, also when inline comments
    were posted, so the next run knows where to start.
  - The CLAUDE.md files are listed directly (this project keeps its rules in .claude/CLAUDE.md).
  - Bugs that depend on input or state are flagged when the agent can name a concrete valid case
    (boundary value, wraparound, request sequence) and the wrong result; the plugin dropped all of
    them. For a device, most real bugs are of this kind. Guesses are still not flagged.
-->

Provide a code review for the given pull request.

Arguments: `<owner>/<repo>/pull/<number> --head <sha> [--full] [--comment]`.
`--head` is the newest commit of the PR. `--full` reviews the whole PR instead of only the new commits.

**Agent assumptions (applies to all agents and subagents):**
- All tools are functional and will work without error. Do not test tools or make exploratory calls. Make sure this is clear to every subagent that is launched.
- Only call a tool if it is required to complete the task. Every tool call should have a clear purpose.

To do this, follow these steps precisely:

1. Launch a haiku agent to check if the pull request is closed or a draft. If it is, stop and do not proceed.
   Do not stop for any other reason: not because Claude has already commented, and not because the change looks small or trivial.

   Note: Still review Claude generated PR's.

2. Decide the scope of this review:
   - Read the PR's comments with `gh pr view <PR> --comments` and find the newest comment that contains a marker of the form `<!-- reviewed-up-to: <sha> -->`.
   - If `--full` was given, or there is no such marker, the scope is **the whole PR**: get the diff with `gh pr diff <PR>`.
   - Otherwise the scope is **the new commits**: get the diff with `git diff <marker sha> <head sha>` and the commit list with `git log --oneline <marker sha>..<head sha>`.
     If the marker sha equals the head sha, post nothing and stop: this commit was already reviewed.
     If `git diff` fails (for example after a force push), fall back to the whole PR.
   Pass the scope and its diff to every agent below. Agents review only that diff, but may read the rest of the PR for context.

3. The CLAUDE.md files for the compliance check are `.claude/CLAUDE.md` (this project's review rules) and, if they exist, `CLAUDE.md` in the repository root and in directories containing files modified in the scope.

4. Launch a sonnet agent to view the diff in scope and return a summary of the changes

5. Launch 4 agents in parallel to independently review the changes. Each agent should return the list of issues, where each issue includes a description and the reason it was flagged (e.g. "CLAUDE.md adherence", "bug"). The agents should do the following:

   Agents 1 + 2: CLAUDE.md compliance sonnet agents
   Audit changes for CLAUDE.md compliance in parallel. Note: When evaluating CLAUDE.md compliance for a file, you should only consider CLAUDE.md files that share a file path with the file or parents. `.claude/CLAUDE.md` applies to every file.

   Agent 3: Opus bug agent (parallel subagent with agent 4)
   Scan for obvious bugs. Focus only on the diff itself without reading extra context. Flag only significant bugs; ignore nitpicks and likely false positives. Do not flag issues that you cannot validate without looking at context outside of the git diff.

   Agent 4: Opus bug agent (parallel subagent with agent 3)
   Look for problems that exist in the introduced code. This could be security issues, incorrect logic, etc. Only look for issues that fall within the changed code.

   **CRITICAL: We only want HIGH SIGNAL issues.** Flag issues where:
   - The code will fail to compile or parse (syntax errors, type errors, missing imports, unresolved references)
   - The code will definitely produce wrong results regardless of inputs (clear logic errors)
   - The code produces a wrong result for a concrete input or state that is valid according to docs/register-map.md or the Modbus spec (for example a boundary value, a wraparound, or a specific sequence of requests). Name the case and the wrong result it gives.
   - Clear, unambiguous CLAUDE.md violations where you can quote the exact rule being broken

   Do NOT flag:
   - Code style or quality concerns
   - Guesses ("this might fail if..."): issues where you cannot name a concrete valid case and the wrong result
   - Subjective suggestions or improvements

   If you are not certain an issue is real, do not flag it. False positives erode trust and waste reviewer time.

   In addition to the above, each subagent should be told the PR title and description. This will help provide context regarding the author's intent.

6. For each issue found in the previous step, launch parallel subagents to validate the issue. These subagents should get the PR title and description along with a description of the issue. The agent's job is to review the issue to validate that the stated issue is truly an issue with high confidence. For example, if an issue such as "variable is not defined" was flagged, the subagent's job would be to validate that is actually true in the code. For an issue that depends on input or state, the subagent should check that the named case is valid according to docs/register-map.md or the Modbus spec, and trace the code to confirm it gives the stated wrong result. Another example would be CLAUDE.md issues. The agent should validate that the CLAUDE.md rule that was violated is scoped for this file and is actually violated. Use Opus subagents for bugs and logic issues, and sonnet agents for CLAUDE.md violations.

7. Filter out any issues that were not validated in step 6. This step will give us our list of high signal issues for our review.

8. Output a summary of the review findings to the terminal:
   - If issues were found, list each issue with a brief description.
   - If no issues were found, state: "No issues found. Checked for bugs and CLAUDE.md compliance."

   If `--comment` argument was NOT provided, stop here. Do not post any GitHub comments.

9. If issues were found, create a list of all comments that you plan on leaving. This is only for you to make sure you are comfortable with the comments. Do not post this list anywhere. Then post inline comments for each issue using `mcp__github_inline_comment__create_inline_comment` with `confirmed: true`. For each comment:
   - Provide a brief description of the issue
   - For small, self-contained fixes, include a committable suggestion block
   - For larger fixes (6+ lines, structural changes, or changes spanning multiple locations), describe the issue and suggested fix without a suggestion block
   - Never post a committable suggestion UNLESS committing the suggestion fixes the issue entirely. If follow up steps are required, do not leave a committable suggestion.

   **IMPORTANT: Only post ONE comment per unique issue. Do not post duplicate comments.**

10. Always finish by posting one summary comment with `gh pr comment`, in the format shown at the end, also when inline comments were posted. It must contain the marker with the head sha, so the next run knows where to start.

Use this list when evaluating issues in Steps 5 and 6 (these are false positives, do NOT flag):

- Pre-existing issues (code outside the diff in scope)
- Something that appears to be a bug but is actually correct
- Pedantic nitpicks that a senior engineer would not flag
- Issues that a linter will catch (do not run the linter to verify)
- General code quality concerns (e.g., lack of test coverage, general security issues) unless explicitly required in CLAUDE.md
- Issues mentioned in CLAUDE.md but explicitly silenced in the code (e.g., via a lint ignore comment)

Notes:

- Use gh CLI to interact with GitHub (e.g., fetch pull requests, create comments). Do not use web fetch.
- Create a todo list before starting.
- You must cite and link each issue in inline comments (e.g., if referring to a CLAUDE.md, include a link to it).
- The summary comment has this format. The first line names the scope: `whole PR` or `commits <marker sha, 7 characters>..<head sha, 7 characters>`. The result line is either "No issues found. Checked for bugs and CLAUDE.md compliance." or "Found N issue(s), see the inline comments." followed by one line per issue.

---

## Code review (<scope>)

<result>

<!-- reviewed-up-to: <full head sha> -->

---

- When linking to code in inline comments, follow the following format precisely, otherwise the Markdown preview won't render correctly: https://github.com/anthropics/claude-code/blob/c21d3c10bc8e898b7ac1a2d745bdc9bc4e423afe/package.json#L10-L15
  - Requires full git sha
  - You must provide the full sha. Commands like `https://github.com/owner/repo/blob/$(git rev-parse HEAD)/foo/bar` will not work, since your comment will be directly rendered in Markdown.
  - Repo name must match the repo you're code reviewing
  - # sign after the file name
  - Line range format is L[start]-L[end]
  - Provide at least 1 line of context before and after, centered on the line you are commenting about (eg. if you are commenting about lines 5-6, you should link to `L4-7`)
