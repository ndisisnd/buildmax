# buildmax

buildmax takes a web app or a tool from an idea to live, inside Claude Code. You say what you want, approve a short spec, and try the result in a preview. buildmax guides Claude through the rest: tests first, checks before each commit, a strict review, the pull request, and the release.

The three steps are **spec, build, ship**. Accepting the preview is the go-ahead to ship.

## Install

Start Claude Code in your project with this folder as a plugin:

```
claude --plugin-dir /path/to/buildmax
```

Then type `/buildmax:setup` once in each project, and type the line that it ends with. It commits only what setup added or changed, and leaves your other work alone.

## Commands

| You type | What happens |
|---|---|
| `/buildmax:setup` | Adds the commit rule, the test and lint tools, and the checks before each commit. |
| `/buildmax:spec <idea>` | Writes a short spec with you: what it does, and how you can tell. |
| `/buildmax:approve` | You approve the spec. Nothing is built before that. |
| `/buildmax:build` | Builds it, has it reviewed, and opens a preview. Type it again to go on after a stop. |
| `/buildmax:accept <results>` | You paste the results of the testing guide in the preview. When all steps pass, it ships. |
| `/buildmax:small <change>` | A small change or bug fix without a spec, from request to preview. |
| `/buildmax:retry <ticket or finding> <hint>` | Has stopped work tried again. |
| `/buildmax:cancel <ticket or finding> <reason>` | Drops work, or lets it pass a check. A leaked secret never passes. |
| `/buildmax:restore` | Brings back the live version from before the last feature. |

While buildmax works, it shows a short progress block: at the start of each step, every 5 minutes of work, and at the end. It says what is done, what happens now and what comes next. The updates stop while buildmax waits for you.

You can also just ask in plain words, such as "fix the total of an empty cart".

## What it needs

- Claude Code, git, Python 3.9 or newer, and Node for web apps.
- The `cook` skill in `~/.claude/skills/cook`, which picks the tools for your project's language.
- prek, Gitleaks and OSV-Scanner. Setup installs them with Homebrew when they are missing.
- To go live: the `vercel` or `wrangler` tool, logged in, and a project that is connected to it. For pull requests: GitHub's `gh`, logged in.
- For critical journeys: Playwright's browser. The line at the end of the setup installs it.

## Good to know

- Without Vercel or Cloudflare, the preview opens on your own computer. Vercel makes the first upload of a new project its live version, so the first preview opens on your computer too.
- On Vercel, the preview uses the `.env` of your computer, and the live app uses the settings at Vercel. So add a new setting there before you accept.
- On Cloudflare, the first preview of a new project makes an empty Worker, and nothing is live until you accept. Old previews stay online there until you delete them.
- A small change that touches the heart of the app moves to the full route, with a spec. Its work is kept.
- When buildmax itself has a fault, it says so in one sentence and logs it. Running the same command again is safe.
- buildmax never changes a live database. It gives you the commands for the backup and the change.
- New projects made with Vite work as they are. A project with TypeScript 7 and no linter needs Oxlint first, and setup says how.

## Not proven yet

- GitHub and OSV-Scanner were only tried with stand-ins, not with a real account.
- Vercel was tried on a real free account with one small app. Its own deploys from GitHub, a domain of your own, and an app with server code were not.
- Cloudflare was tried on a real account with one small app of static files. Its own builds from GitHub, a domain of your own, and a Worker with code or data were not.
- Large features had no real use yet, tickets that are built at the same time were tried once, and yarn and bun never.
- Mobile apps come in a later version.
