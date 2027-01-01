# Changelog

All notable changes to this project will be documented here.

## 2027-01-01

### [42] — Call this version 0.3.3, after a real build of 55 minutes

buildmax now says that it is version 0.3.3. In a real build with 55 minutes of work, all 11 progress updates appeared, with no expiry notice and no restart. This is phase 3, the last of the plan.

Spec: buildmax-v0.3.3 (.nxtup/done/buildmax-v0.3.3.md)

- `.claude-plugin/plugin.json`, `pyproject.toml`, `uv.lock`, `README.md`: Changed the version from 0.3.2 to 0.3.3
- `README.md`: Changed what it says about the updates: they last as long as the work, except with `claude -p`
- Tried in real sessions with Sonnet: updates paused at an open preview and at a decision, and went on after `/buildmax:retry`. A second, idle session in the same project got none
- Tried: with `claude -p`, Claude started the timer as before. When Claude Code was killed, the watch ended within 4 seconds
- Not tried in a real session: an update in the middle of a running turn with this version, two sessions that both work, and a computer that sleeps

### [41] — Keep progress updates running for the whole session

Progress updates now go on until the work is done, without the "Monitor expired" notice after 30 minutes. They pause while buildmax waits for you, and go on by themselves. With two sessions open in one project, only the one that does the work shows them. This is phase 2 of the plan, and no long real build has tried it yet.

Spec: buildmax-v0.3.3 (.nxtup/in progress/buildmax-v0.3.3.md)

- `.claude-plugin/plugin.json`: Added a monitor, which Claude Code starts with every session
- `src/buildmax/progress.py`: Added the session watch, which shows each feature that its own session works on
  - `work` prints the command of the 30-minute timer only where no session watch runs, as with `claude -p`. Such a timer ends when a watch starts, or when another session takes over
  - The watch ends itself when Claude Code is killed. A fault in it is logged once, and the next `work` asks for the timer
  - It holds its place in one empty file in the system's temporary folder, so it writes nothing in a project without buildmax
- `src/buildmax/state.py`: Added the key `claude`, the process number of the session that does the work
- `tests/test_progress.py`, `tests/test_claude_code.py`: Added tests of these
- Follow-up: where Bash commands get another temporary folder than the watch, buildmax does not see the watch and asks for the timer as before

### [40] — Prove that progress updates can outlive 30 minutes

Progress updates will no longer stop with a "Monitor expired" notice after 30 minutes. A watch that belongs to the plugin itself turns out to last for the whole session. This is phase 1 of the plan, and changes no code yet.

Spec: buildmax-v0.3.3 (.nxtup/in progress/buildmax-v0.3.3.md)

- Tried in real sessions of Claude Code 2.1.358 with Haiku: a monitor declared by a plugin still printed at minute 40, with no expiry notice, and each line woke the idle main thread
- `CLAUDE_PID` is the same in the monitor, the Bash tool, a skill's own command and hooks, also after `/clear`. It tells two sessions in one project apart. The session ID goes stale in the monitor after `/clear`
- After leaving and resuming, one new monitor runs, with a new `CLAUDE_PID`
- The monitor ends with the session, but not when Claude Code is killed: then its parent process changes, and it has to end itself
- An idle main thread showed all 13 blocks. During a running turn this depends on the wording: 3 of 3 with the best one, in a small sample
- Chosen: the plugin monitor, matched by `CLAUDE_PID`
- Not tried: other models, other systems than macOS, and a computer that sleeps

### [39] — Call this version 0.3.2

buildmax now says that it is version 0.3.2.

Spec: buildmax-v0.3.2 (.nxtup/done/buildmax-v0.3.2.md)

- `.claude-plugin/plugin.json`, `pyproject.toml`, `uv.lock`, `README.md`: Changed the version from 0.3.1 to 0.3.2

### [38] — Invite a plain yes wherever approval is asked

When buildmax needs your approval, it now asks for it in your own words or with the command, and the README names both ways.

Spec: buildmax-v0.3.2 (.nxtup/done/buildmax-v0.3.2.md)

- `src/buildmax/build.py`: The refusal of an unapproved build says to ask the user
- `src/buildmax/brief.py`: The refusal for a changed spec says to ask the user, and tells a helper to stop and report
- `README.md`: The `/buildmax:approve` row names both ways
- `tests/test_build.py`, `tests/test_helper.py`: Expect the new messages

### [37] — Approve a spec in your own words

After reading a spec, you can now reply "approved", "lgtm" or "let's go" and buildmax records the approval. It does not start the build, and the command still works.

Spec: buildmax-v0.3.2 (.nxtup/in progress/buildmax-v0.3.2.md)

- `skills/approve/SKILL.md`: Claude can now start the skill; the description says when it must and must not
- `skills/spec/SKILL.md`: Ask for approval in any words, and say which replies are not a yes
- `src/buildmax/allow.py`: No permission question for the main thread with no argument or a plain feature name
- `src/buildmax/approve.py`: Opening comment
- `tests/test_spec.py`, `tests/test_claude_code.py`: Tests for the above

### [36] — Plan a change before building it

Every change to how buildmax works is now planned with /nxtup before any file is edited.

- `CLAUDE.md`: Added the "Planning" section

### [35] — Call this version 0.3.1

buildmax now says that it is version 0.3.1.

Spec: buildmax-v0.3.1 (.nxtup/done/buildmax-v0.3.1.md)

- `.claude-plugin/plugin.json`, `pyproject.toml`, `uv.lock`, `README.md`: Changed the version from 0.3.0 to 0.3.1

### [34] — Start every feature branch with feat/

Every branch that buildmax makes for a feature now starts with feat/, such as feat/csv-export. The spec and the commands keep the short name, and features that are already open keep their old branch.

Spec: buildmax-v0.3.1 (.nxtup/in progress/buildmax-v0.3.1.md)

- `src/buildmax/state.py`: Added the branch of a feature to the saved state
- `src/buildmax/spec.py`, `small.py`, `branches.py`: Changed the branches that are made to `feat/<name>`, with short folder names
- `src/buildmax/build.py`, `checks.py`, `decide.py`, `helper.py`, `release.py`, `ship.py`, `work.py`: Changed each git call to use the branch and not the name
- `src/buildmax/guard.py`, `log.py`, `skills/spec/SKILL.md`: Updated the wording
- `tests/`: Added tests of tickets, repairs, small changes, shipping and the pull request on `feat/` branches

### [33] — Refresh a project's commit checks when a feature opens

Opening a feature now brings the project's copy of the commit checks up to date, so that nobody has to run setup again after updating buildmax.

Spec: buildmax-v0.3.1 (.nxtup/in progress/buildmax-v0.3.1.md)

- `src/buildmax/prek.py`: Added a refresh of the copy, for projects that have one
- `src/buildmax/spec.py`: Changed opening a feature, which now refreshes the copy
- `tests/test_setup.py`: Added tests with and without a copy

### [32] — Remove the sign-in note for a private repo

The README no longer tells people to sign in to GitHub to install buildmax, because the repo is now public.

- `README.md`: Removed the paragraph about installing from a private repo

### [31] — Make buildmax installable from its own marketplace, and ask for cook first

People can now install buildmax in Claude Code with two commands. Setup says that cook is needed, and how to get it, before it changes anything.

- `.claude-plugin/marketplace.json`: Added the `ndisisnd` marketplace, which lists buildmax
- `.claude-plugin/plugin.json`: Added author, links and the MIT license, and the need for cook to the description
- `src/buildmax/setup_repo.py`: Changed setup, which now stops without changing anything when cook is missing, and says "You can start buildmaxxing" when it succeeds
- `src/buildmax/tools.py`: Removed the later check for a missing cook
- `tests/test_setup.py`: Added tests of both messages
- `README.md`: Added the title, the steps to install cook and buildmax, how to update, a diagram and a FAQ
- `LICENSE.md`, `SECURITY.md`, `llms.txt`: Added

### [30] — Call this version 0.3.0

buildmax now says that it is version 0.3.0. It still called itself 0.1.0, although version 0.2.0 was merged and 0.3.0 is built.

Spec: buildmax-v0.3.0 (.nxtup/done/buildmax-v0.3.0.md)

- `.claude-plugin/plugin.json`, `pyproject.toml`, `uv.lock`: Changed the version from 0.1.0 to 0.3.0

### [29] — Show how far shipping is, and let a cancel take the go-ahead back

Shipping now shows the same progress block, and says if the last checks, the merge or the new version going online is what runs now. A cancel during shipping stops it, as long as the merge has not begun. This is phase 5, the last one of the plan.

Spec: buildmax-v0.3.0 (.nxtup/in progress/buildmax-v0.3.0.md)

- `src/buildmax/ship.py`, `release.py`: Added the blocks. The last one is made before the feature is closed and its state is gone
- `src/buildmax/decide.py`: Changed `/buildmax:cancel` after the preview was accepted: it takes the acceptance back, so `/buildmax:build` opens the preview again. During the merge itself it is refused
- `src/buildmax/release.py`: Changed `/buildmax:restore`, which is refused while the new version is still being put online
- `src/buildmax/build.py`: Changed a fault that is reported while the feature ships: it is refused at once, and says what to do
- `src/buildmax/changelog.py`: Changed the command for the entry, which now runs in the background
- `src/buildmax/progress.py`: Fixed updates that stopped when a repair during shipping needed another preview
- `src/buildmax/state.py`: Added `release.merging` to the description of the state
- `README.md`: Added what the user sees
- `tests/`: Added tests of these
- Tried in real sessions: one call of 16 minutes showed its update every 5 minutes, and three features went from build to merged

### [28] — Show how far a spec and a build are, at the start, every 5 minutes and at the end

You now see a short progress block when a spec or a build begins, every 5 minutes while it works, and when it is finished or needs you. Long steps run in the background, so that the updates can come through. This is phase 4 of the plan, and shipping follows.

Spec: buildmax-v0.3.0 (.nxtup/in progress/buildmax-v0.3.0.md)

- `src/buildmax/build.py`: Added the blocks, and a lock so that two calls for one feature never work at the same time: the second waits, and goes on from the new state
- `src/buildmax/spec.py`, `preview.py`: Added the start, wait and end blocks
- `src/buildmax/decide.py`: Changed `/buildmax:cancel`, which now also stops a call that still runs
- `src/buildmax/progress.py`: Changed what the main thread is told. In a build it ends its turn with the start block
- `skills/`: Changed build, small, spec, retry and cancel: long commands run in the background without a timeout, and blocks are shown as printed
- `tests/`: Added tests of these
- Tried in real sessions: in a last round of 8 builds, 7 showed the start block. Whether it is shown depends on the model

### [27] — Time the progress block, every 5 minutes of work

A timer can now print the progress block every 5 minutes while buildmax works, and it stops when buildmax waits for the user. It starts without a permission question, and every other command of that kind is still left to the user. Nothing starts it yet. This is phase 3 of the plan.

Spec: buildmax-v0.3.0 (.nxtup/in progress/buildmax-v0.3.0.md)

- `src/buildmax/progress.py`: Added the timer, which runs in Claude Code's Monitor tool. Each feature has one at most, and `work` prints its command when none runs
- `src/buildmax/state.py`: Added how many blocks the timer has shown, so that a new timer repeats none
- `src/buildmax/allow.py`, `hooks/hooks.json`: Security: allowed exactly this command in Monitor, and only for the main thread
- `tests/test_progress.py`, `test_claude_code.py`: Added tests of these

### [26] — Write a progress block from what is really saved

buildmax can now write a short block that says how far a spec, a build or a release is, what is done, what happens now and what comes next. It is made from the saved state, so it never claims something that did not happen. Nothing shows it yet. This is phase 2 of the plan.

Spec: buildmax-v0.3.0 (.nxtup/in progress/buildmax-v0.3.0.md)

- `src/buildmax/progress.py`: Added the block, and `work`, `wait` and `finish`, with which a stage says that it goes on, waits for the user, or is finished
  - The bar counts finished steps and never falls within a stage. The clock stops while buildmax waits for the user
  - A fault in it goes to the log and never stops a stage
- `src/buildmax/state.py`: Added the key `progress` to the description of the state
- `tests/test_progress.py`: Added tests of each stage, a repair, a small change and a stage that waits
- Follow-up: when the user finds a fault in the preview, the build begins a new bar

### [25] — Prove that a timer can report progress while buildmax works

Long stages will show a short progress block every 5 minutes. This needs a timer that can speak up while nothing else happens, and Claude Code's Monitor tool turns out to do that. This is phase 1 of the plan, and changes no code yet.

Spec: buildmax-v0.3.0 (.nxtup/in progress/buildmax-v0.3.0.md)

- Tried in real sessions, with a tick each 10 or 20 seconds: each tick woke the idle main thread, about a second after it was printed, also while a background command ran
- Lines that are printed together arrive as one message, and the model copied them exactly
- At its time limit the timer is stopped, and the main thread is told
- The permission hook gets the tool name `Monitor`, with `command`, `description` and `timeout_ms`. Without its yes the timer needs the user's approval, and with it the timer starts at once
- The output of a background command could be read without a question
- Chosen: Monitor, so its replacement is not needed

### [24] — Keep the start files on the helper's command line, and measure real builds

Trial builds showed that the main agent could put the file names on a new line, which stopped the helper before it began. The instruction now rules that out, and it did not happen again. In a very small app, start files make no clear difference to speed: the gain is for larger projects, as in the benchmark. This is phase 4, the last of the plan.

Spec: buildmax-v0.2.0 (.nxtup/done/buildmax-v0.2.0.md)

- `src/buildmax/build.py`: Fixed the instruction, which now says that the paths stay on the line of the command
- `tests/test_claude_code.py`: Added the case of paths on a second line, which is still left to the user
- Measured before start files (entry 16, 4 builds, other jobs): a helper read for 7.6 s (2,060 lines, 14 of them again, 0.9 failed tries)
- Measured on one small app, for each helper: 4.5 s before (5 builds, 8 helpers, 131 lines) and 4.3 s after (6 builds, 8 helpers, 140 lines). Both had no line read again and no failed try. This is no clear gain
- Measured: 7 of these 8 helpers got start files, all on the right line. They changed 24 of the 34 named files, and only one changed file that existed was not named
- Follow-up: in about half of the builds, before and after, the app's download test passed only at the second try, which led to a repair. The cause is not known

### [23] — Start helpers from the files that are already known

When the main agent already knows which files matter, it now passes them on, and the helper starts from those with a list of what each file holds. In a benchmark on a large app, helpers finished reading in 27% less time and overlooked no more files than before. This is phase 3 of the plan.

Spec: buildmax-v0.2.0 (.nxtup/in progress/buildmax-v0.2.0.md)

- `src/buildmax/outline.py`: Added the section "Start here, not a limit", with the functions and classes of each file and their lines, for TypeScript, JavaScript and Python
- `src/buildmax/brief.py`, `helper.py`: Added paths to `brief` and `code`. A path that does not exist or lies outside the project is left out
- `src/buildmax/build.py`, `skills/build/SKILL.md`: Added the instruction to name up to 8 files that the main agent already knows, and never to read code just for this
- `src/buildmax/allow.py`: Changed the permission hook to allow paths, in single quotes where needed, only when a helper starts
- `tests/test_helper.py`, `test_claude_code.py`, `test_build.py`: Added tests of these
- Measured: 15 runs each with Sonnet 5.6. Reading took 24.7 s with start files and 34.0 s without, with 1,587 and 1,751 lines, and 3 and 5 of 48 files missed. The instruction to read in one step, by itself, showed no gain this time (35.1 s)

### [22] — Prove Vercel on a real account

A small app went live on a real Vercel account, with its next preview online, a broken version caught and taken back, and a new version after that. The trial showed five faults, which are repaired. The most important one: a release after a restore was called failed, although it was live.

Spec: buildmax-v0.1.0 (.nxtup/done/buildmax-v0.1.0.md)

- `src/buildmax/hosts.py`: Fixed previews with an older Vercel tool, releases after a restore, and the restore on the free plan, and stopped the links to `.env` files from being uploaded
- `src/buildmax/release.py`: Fixed a feature being called shipped when the user had restored the version before and dropped the repair
- `tests/test_preview.py`, `test_release.py`: Added tests of these, and changed the stand-in to answer as the real tool does
- `README.md`: Changed what is proven on Vercel, and added where its settings come from

### [21] — Prove Cloudflare on a real account

A small app went from setup to live on a real Cloudflare account, with its preview online, a broken version caught and taken back, and a new version after that. The trial showed that the testing guide was missing on the inner pages of an app, which is repaired.

Spec: buildmax-v0.1.0 (.nxtup/done/buildmax-v0.1.0.md)

- `src/buildmax/show.py`: Fixed the guide on inner pages, and a preview without an address, which now opens on the user's computer
- `src/buildmax/hosts.py`: Fixed the address of a live app at Cloudflare that also has timers or routes, or has no address
- `tests/test_preview.py`, `test_release.py`: Added tests of these, and changed the stand-ins to answer as the real tool does
- `README.md`: Changed what is proven on Cloudflare, and what stays online there

### [20] — Let Claude open the spec step by itself

When a small change turns out to be large, Claude can now open the spec step without a permission question. This takes away one interruption and approves nothing: only the user can approve a spec.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/allow.py`, `hooks/hooks.json`: Changed to allow the spec skill for the main thread, and no other skill
- `tests/test_claude_code.py`: Added a test of this

### [19] — Take a new web app from setup to live

A new web app now goes from setup to live with only buildmax's own steps, tried from start to end with a real model on a stand-in for the host. The trial showed what was in the way, and that is repaired: tools now install next to TypeScript 5, 6 and 7, setup ends with one line that keeps only its own files in git, and an approval commits the spec by itself. A fault in buildmax is told in one plain sentence. This is phase 15, the last one, of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `README.md`: Added what buildmax does, how to start it, its commands and what is not proven yet
- `src/buildmax/tools.py`, `branches.py`: Fixed the setup of web projects, with versions that fit the project's TypeScript and the real reason when an install fails
- `src/buildmax/setup_repo.py`: Added the closing line that commits only what setup changed
- `src/buildmax/crash.py`: Added a log row and a plain sentence for a fault in buildmax itself
- `src/buildmax/approve.py`, `skills/approve/SKILL.md`: Changed so that an approval commits the spec, and frees a ticket that the old spec had stopped
- `src/buildmax/ship.py`: Fixed a crash before the pull request when the user had accepted a review finding
- `src/buildmax/helper.py`, `brief.py`: Added a safe way for a helper to delete files that nothing uses any more
- `src/buildmax/review.py`, `agents/reviewer.md`: Changed so that a whole unused file can be reported
- `src/buildmax/decide.py`: Fixed that letting a check pass could stop again at once
- `src/buildmax/`, `skills/build/SKILL.md`, `skills/spec/SKILL.md`: Changed the other scripts and texts to fit these
- `tests/`: Added tests of these
- Follow-up: GitHub, Vercel, Cloudflare and OSV-Scanner still need a first try with a real account

### [18] — Make a small change without a spec

A small change or a bug fix now goes from the request to the preview with no spec and no tickets. The user asks in plain words, and that is the approval. A bug fix still comes with a test that failed first. When the real change turns out to touch stored data, an API or a critical journey, it cannot ship this way and moves to the full route with its work kept. This is phase 14 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/small.py`, `skills/small/SKILL.md`: Added the short route, and the rules by which a change must leave it
- `src/buildmax/spec.py`: Changed so that `open` brings a small change to the full route
- `src/buildmax/allow.py`: Changed to allow the script of the short route without a question
- `src/buildmax/accept.py`: Changed so that "all passed" without a name goes to the only preview that waits
- `src/buildmax/ship.py`: Fixed a feature in a folder of its own being asked for its changelog entry twice
- `src/buildmax/`: Changed the other scripts to work for a feature without a spec
- `tests/test_small.py`, `test_spec.py`, `test_claude_code.py`, `conftest.py`: Added tests of these, and made the tests share one prepared project
- Follow-up: going on by the full route after the switch has not been tried with a real model

### [17] — Ship a feature until it is live

When the last checks pass, buildmax now merges the feature and brings it to the people who use it. A web app goes live on Vercel or Cloudflare, and a tool gets a tagged release. Then buildmax tries what is live, and when something is wrong, says so at once and offers to bring the version before back. A change that deletes stored data waits for a backup and the user's yes. This is phase 13 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/release.py`: Added the merge, the way to live or a release, the restore and the closing of a feature
- `src/buildmax/migrations.py`: Added the trial of a migration on an empty local database, and the rule about backups
- `src/buildmax/smoke.py`: Added the smoke tests of a live app and a released tool
- `src/buildmax/tags.py`: Added the version number, the tag and the release at GitHub
- `src/buildmax/hosts.py`: Added what is live, deploy and restore for Vercel and Cloudflare
- `skills/restore/SKILL.md`: Added `/buildmax:restore`, which only the user can start
- `src/buildmax/ship.py`: Changed to run the full test suite and the migration check before the merge
- `src/buildmax/helper.py`, `brief.py`: Changed so that a helper that ends without finishing counts as a failed try, and one that cannot go on stops the ticket at once
- `src/buildmax/`, `skills/build/SKILL.md`, `pyproject.toml`: Changed the other scripts, texts and test settings to fit these
- `tests/`: Added tests of these
- Follow-up: no real GitHub, Vercel or Cloudflare account has been used

### [16] — Check an accepted feature and open its pull request

When the user accepts a feature, buildmax now goes on by itself. It takes in the newest main branch, runs the last checks side by side, writes one changelog entry for the whole feature, and opens the pull request. A problem goes back to be repaired, or waits for the user, who can let anything pass with a reason, except a leaked secret. Helpers are also told to open all the files they need in one step. This is phase 12 of the buildmax v0.1.0 plan, with phases 1 and 2 of v0.2.0.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/ship.py`: Added the way from acceptance to the pull request
- `src/buildmax/journeys.py`: Added the browser test of a journey that a spec calls critical
- `src/buildmax/changelog.py`: Added the entry of a feature, with its form and number
- `src/buildmax/branches.py`, `work.py`, `brief.py`: Moved here from `build.py` and `helper.py`, which had grown too long
- `src/buildmax/scans.py`, `checks.py`: Added secrets in the history and exceptions with an end date, and changed the changelog check to pass once the build is finished
- `src/buildmax/decide.py`, `skills/cancel/SKILL.md`, `skills/retry/SKILL.md`: Changed to let a problem pass with a reason, and to go on without another question
- `src/buildmax/`, `skills/build/SKILL.md`: Changed the other scripts to fit these
- `agents/helper.md`: Added the instruction to open all needed files in one step
- `tests/`: Added tests of these
- Measured: in 4 trial builds with that instruction, a helper read for 7.6 s on average (2,060 lines, 14 of them again, 0.9 failed tries). In 9 earlier builds without it, 4.7 s (124 lines, 3 again, 0.4 failed tries). The jobs differed, so this shows neither a gain nor a loss
- Follow-up: the real GitHub and the real OSV-Scanner have not been tried

### [15] — Preview a feature with a testing guide

After the review, buildmax runs the tests that prove the spec, and opens the finished feature for the user to try. The page holds a small testing guide: steps to check by hand, each with pass, fail and a comment, and a button that copies the results. Pasting them into Claude Code accepts the feature, or sends what failed back to be repaired. A project that is connected to Vercel or Cloudflare gets its preview online there, any other on the user's computer. This is phase 11 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/criteria.py`: Added the acceptance tests, which reuse the tests with the spec's IDs
- `src/buildmax/preview.py`: Added the steps of the guide, and what follows from the user's results
- `src/buildmax/show.py`: Added the throwaway copy that is previewed, on this computer or online
- `src/buildmax/hosts.py`: Added previews on Vercel and Cloudflare, apart from the live version
- `src/buildmax/guide.js`: Added the panel, which is only ever in the throwaway copy
- `src/buildmax/accept.py`, `skills/accept/SKILL.md`, `hooks/hooks.json`: Added the way to hand in the results, which only the user can use
- `src/buildmax/build.py`, `helper.py`, `skills/build/`: Changed to go on to the preview, to repair what the user reports, and with tickets on, to check a ticket's size against what it really changed and to remove merged folders
- `src/buildmax/run_tests.py`, `scans.py`, `checks.py`, `decide.py`, `state.py`: Changed to share code, to run tests by name, and to store the preview
- `tests/test_preview.py`, `test_helper.py`, `test_review.py`, `test_run_tests.py`: Added tests of these
- Follow-up: no real upload to Vercel or Cloudflare has been tried

### [14] — Review a finished feature, and build without tickets by default

When everything is built, a separate reviewer looks at the whole change by itself. It reports only Critical or Major problems, and a script refuses each finding without proof. A helper repairs what was found, and after two rounds the user decides about what is still open. Tickets are now off unless the user turns them on, because a small feature is built faster without them. This is phase 10 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `agents/reviewer.md`: Added the reviewer, which cannot use the edit tools
- `src/buildmax/review.py`: Added what the reviewer sees, the proof that each finding needs, and the findings that scripts make themselves: files that became too long, and unreliable tests
- `src/buildmax/build.py`: Changed to start the review and the repairs, and to build without tickets unless the user says `with tickets` or sets `buildmax.tickets`
- `src/buildmax/helper.py`: Changed to repair findings
  - without tickets, files that the user edited stay out of the commit, and a commit that skipped its checks is checked again
- `src/buildmax/decide.py`, `skills/cancel/SKILL.md`, `skills/retry/SKILL.md`: Changed so that the user can accept an open finding with a reason, or have it repaired
- `src/buildmax/allow.py`: Changed so that the reviewer runs its own script without a question
- `src/buildmax/run_tests.py`, `results.py`: Changed to log unreliable tests with their file
- `src/buildmax/scans.py`, `state.py`: Added the shared list of files that nobody edits by hand, and the stored review
- `skills/build/SKILL.md`, `split.md`: Changed so that the steps for tickets are read only when tickets are on
- `tests/test_review.py`, `conftest.py`, `test_build.py`, `test_helper.py`, `test_claude_code.py`, `test_run_tests.py`: Added tests of these
- Follow-up: the reviewer was tried on small features only

### [13] — Let helpers build the tickets

`/buildmax:build` now builds an approved spec. Helpers write the tests first, show that they fail, write the code, and merge each finished ticket into the feature branch. A large ticket gets one helper for the tests and one for the code, which cannot approve a change to those tests. Three failed tries stop a ticket, and the user decides what happens next. The user can also cancel, or turn tickets off. This is phase 9 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/helper.py`: Added the steps of a helper: its brief, the check that new tests fail, and the finish, which tests, commits and merges
- `src/buildmax/decide.py`, `skills/cancel/SKILL.md`, `skills/retry/SKILL.md`: Added the commands to cancel, and to try a stopped ticket again, which only the user can start
- `src/buildmax/allow.py`: Added the permission for helpers to edit in the folder of their ticket, without hidden files such as `.env`
  - it replaces `src/buildmax/allow_kermit.py`, which is removed
- `agents/helper.md`, `skills/build/SKILL.md`: Added the instructions for the helpers and for the build
- `src/buildmax/build.py`: Changed to start all tickets that can start, to say what comes next, and to build without tickets
- `src/buildmax/checks.py`, `run_tests.py`: Added checks and test runs for given files
- `src/buildmax/state.py`: Changed to describe what a ticket now stores
- `hooks/hooks.json`, `pyproject.toml`: Changed to use the new permission file, and to mark tests that start pytest
- `tests/test_helper.py`, `test_build.py`, `test_claude_code.py`: Added tests of these
- Follow-up: a test that depends on another can be merged as unreliable, which the reviewer should catch (phase 10)
- Follow-up: tickets built at the same time were tested, but not yet tried with a real model

### [12] — Check buildmax's own commits with prek

Commits to buildmax itself now go through the same kind of checks that it gives other projects: secrets first, then lint, formatting, merge conflicts and very large files.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `prek.toml`: Added the checks, which use the tools that this repo has already
  - a new clone needs `prek install --git-dir .git` once

## 2026-12-31

### [11] — Run only the tests that a change can affect

buildmax now runs the tests that belong to a change, and leaves the full set for just before the merge. A pass is reused when nothing that could affect it changed. A test that fails and then passes by itself is reported as unreliable and does not stop the work. This is phase 8 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/run_tests.py`: Added the test runs, for the work of one ticket or for the whole project
  - Vitest chooses the related tests itself; for pytest, buildmax follows the imports of the project
  - a change to settings or other files that are not code runs all tests of that part, and says why
  - tests run in another order than they are written, so that one that needs another is found without an extra run
  - any other test command always runs whole
- `src/buildmax/checks.py`: Changed to share how a part's tools and their versions are found
  - npm packages now count by name and version, so that results are reused between the main folder and the tickets
- `src/buildmax/build.py`: Changed so that a ticket with only wording stays small when the journey is critical, and Python packages are installed when a ticket starts
- `tests/test_run_tests.py`, `test_checks.py`, `test_build.py`: Added tests of these
- Follow-up: a Vitest test that depends on another is found only when the random order swaps the two
- Follow-up: Python tests run one after another, unless the project has pytest-xdist

### [10] — Split an approved spec into tickets

`/buildmax:build` splits an approved spec into a few tickets and shows them, each with its size and the reason. A script checks that no criterion is lost, and marks a ticket with a Critical criterion as large whatever the model says. A ticket can then start in its own branch and folder, with its packages installed. The helpers that do the work come later. This is phase 7 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `skills/build/SKILL.md`: Added the skill that splits the spec, shows the tickets and stops there
- `src/buildmax/build.py`: Added the checks of a split, the size of a ticket with its reason, and the list for the user
  - a ticket starts from the newest feature branch, in a folder beside the project, and waits for the tickets it depends on
  - an interrupted start goes on, and a branch or folder that may hold work is never replaced
  - a build is also refused while the project's own check settings are not committed
- `src/buildmax/spec.py`: Changed the search for a branch's folder into a shared function
- `tests/test_build.py`: Added tests of the split, the folders and the installs
- `tests/conftest.py`, `tests/test_checks.py`: Changed their preparation to fit
- Follow-up: the files behind critical journeys, API contracts and stored data are not recorded yet (phase 11)
- Follow-up: nothing removes the folder of a finished ticket yet
- Follow-up: installs with yarn and bun have not been tried for real

### [9] — Write a spec with the user, and build only what they approved

`/buildmax:spec` turns an idea into a short spec and checks it for gaps. Only the user can approve it, with `/buildmax:approve`, and a build does not start before that. When an approved spec changes, the user approves only what changed. This is phase 6 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `skills/spec/SKILL.md`, `template.md`: Added the skill that writes or changes a spec, and the format
- `skills/approve/SKILL.md`: Added the approval, which only the user can start, and which commits the approved spec
- `src/buildmax/spec.py`: Added opening a feature on its own branch, the checks of a spec, and the list of what is not approved yet
- `src/buildmax/approve.py`: Added the record of an approval
- `src/buildmax/build.py`: Changed to refuse a build when the spec is missing, has problems, or is not approved and committed
- `src/buildmax/state.py`: Added `find`, which tells which open feature a command means, and the approved text of each part
- `tests/test_spec.py`, `test_state.py`, `test_build.py`, `conftest.py`: Added tests of the spec, the approval and the choice of feature
- `tests/test_checks.py`, `test_claude_code.py`: Changed their preparation, because a build now needs a spec
- Follow-up: two features that are open at the same time can pick the same ID prefix, which shows only once both specs are on one branch

### [8] — Check every commit before it is made

A commit now stops when it has badly formatted or broken code, a secret, a package with a serious security problem, or a change that the project does not allow. The checks look only at what changed, and one that passed is not repeated, so a clean commit takes about a second. This is phase 5 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/prek.py`: Added the step that writes `prek.toml`, copies the checks into the shared git folder and installs prek's git hook
  - a project with its own commit checks or git hooks keeps them, and setup says so
- `src/buildmax/checks.py`: Added the checks that prek calls, which log their outcome and reuse a pass
- `src/buildmax/scans.py`: Added the search for secrets with Gitleaks, and the scan of new package problems with OSV-Scanner
- `src/buildmax/state.py`: Added `owner`, which finds the feature and ticket of a branch
- `src/buildmax/setup_repo.py`: Changed to add the commit checks after the tools
- `src/buildmax/log.py`, `results.py`, `tools.py`: Changed to follow cook's Ruff rules, with no change in behaviour
- `pyproject.toml`: Changed to cook's Ruff rules, without those that do not fit
- `tests/test_checks.py`: Added the tests of the commit checks
- `tests/stand_in.sh`, `tests/conftest.py`, `tests/test_setup.py`: Changed to share one stand-in program, which brings the test suite to about 3 seconds
- `tests/test_build.py`, `tests/test_state.py`: Changed to follow the Ruff rules
- Follow-up: the folder of a web ticket needs its packages installed before its first commit (phase 7)
- Follow-up: a project gets newer checks only when setup runs again

### [7] — Give a project the right tools during setup

`/buildmax:setup` now recognises the language of a project and adds the lint, format and test tools that fit, without replacing the ones that are already there. It also installs the programs for the commit checks and scans when they are missing. This is phase 4 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/tools.py`: Added the tools step, which calls the installed `cook` skill with its Claude Code hooks off
  - Biome is added as formatter only to web projects that have no formatter
  - prek, Gitleaks and OSV-Scanner are installed with Homebrew when they are missing
  - a failed install is undone, so that the next run tries again
- `src/buildmax/setup_repo.py`: Changed to run the tools step, and to log "failed" when a part is not done
- `skills/setup/SKILL.md`: Changed to wait when Claude Code moves a long setup to the background
- `tests/test_setup.py`: Added 17 test cases, with stand-ins for every program that could install something
- Follow-up: setup with tools was run on real projects as a script, but not yet inside Claude Code; the move to the background is not tested

### [6] — Read the bundled commit style without asking for permission

Claude Code no longer asks before it reads the commit style that comes with buildmax, so commits follow the real template, also when nobody is there to click. Everything else still needs the usual permission.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/allow_kermit.py`: Added the approval for files whose real path is inside `skills/kermit/`
- `hooks/hooks.json`: Added a `PermissionRequest` hook for Read, which starts only when a permission is needed
- `tests/test_claude_code.py`: Added 6 test cases, with links and `..` that lead out of the folder
- Follow-up: a helper that commits unattended also needs permission to edit `CHANGELOG.md`

### [5] — Set up buildmax and kermit in a repo with one command

`/buildmax:setup` now prepares a repo for buildmax and its commit style in one go. It keeps the text that is already there, and running it again changes nothing. This is phase 3 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/setup_repo.py`: Added the setup, which creates `CHANGELOG.md` when it is missing and keeps one marked block in `CLAUDE.md`, and in `AGENTS.md` when that exists
  - it checks everything before it writes, so a refusal changes nothing
- `skills/setup/SKILL.md`: Added the `/buildmax:setup` command, which only the user can start
- `skills/kermit/`: Added an unchanged copy of kermit v4.0.0, with its licence and version
- `tests/test_setup.py`: Added 13 tests
- Follow-up: Claude Code can ask for permission before it reads the bundled commit template

### [4] — Log every action, and never repeat a check that already passed

Each feature now has a log of what was done, the outcome and how long it took. A check that passed is not run again on the same input, also on another branch, and the log shows the time that this saved. This is phase 2 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/log.py`: Added a log file for each feature branch, where rows are only ever added
- `src/buildmax/results.py`: Added `run_check`, which reuses a saved pass or runs the check, and logs either way
  - failed, flaky and warning results are never reused; a check can have a maximum age or be marked as never reusable
- `tests/test_log.py`, `tests/test_results.py`: Added 23 tests
- Follow-up: the message of a check that crashes goes into the log, so the secret scan must keep secrets out of it

### [3] — Work on several features at once

A repo can now have more than one feature open, so a quick bug fix can move ahead while a bigger feature is still being built. Changing one never affects the others.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/state.py`: Changed the saved state to one entry for each open feature, by branch name
- `src/buildmax/build.py`: Changed each function to name the feature that it works on
- `src/buildmax/guard.py`: Changed the refusal to cover any open build, and to name those that are building
- `tests/`: Changed the tests of state, build, guard and the Claude Code hook to match, with two features writing at once
- Follow-up: nothing closes a feature yet

### [2] — Remember where a build stands, and keep the main thread from building

buildmax now remembers the open feature, its step and its tickets, so interrupted work can go on without repeating what is finished. During a build, only helper agents can edit code and tests with Claude Code's edit tools. This is phase 1 of the buildmax v0.1.0 plan.

Spec: buildmax-v0.1.0 (.nxtup/in progress/buildmax-v0.1.0.md)

- `src/buildmax/state.py`: Added the saved state, one file shared by all worktrees of a repo
  - writes are locked and swapped in whole; a damaged file is reported and never reset
- `src/buildmax/build.py`: Added starting a build, starting and finishing a ticket, and resuming, also after a merge by hand
- `src/buildmax/guard.py`: Added the rule that the main thread does not edit code or tests during a build
- `src/buildmax/claude_code.py`, `hooks/hooks.json`, `.claude-plugin/plugin.json`: Added the connection to Claude Code, as a plugin whose hook blocks when it fails
- `pyproject.toml`, `uv.lock`, `src/buildmax/__init__.py`: Added the Python package, with no packages needed at run time
- `tests/`: Added 34 tests, which run without Claude Code
- `.gitignore`: Added the leftovers of the Python tools
- Follow-up: squash and rebase merges by hand are not recognised as finished work

### [1] — Set up the repo for buildmax

The repo now has a changelog and a commit rule, so that every change to buildmax is explained in plain English from the start.

- `.gitignore`: Added the `.nxtup/` plan folder, which stays on this computer
- `CHANGELOG.md`: Added, with this first entry
- `CLAUDE.md`: Added the kermit commit rule
