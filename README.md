<div align="center"><pre>
██████╗ ██╗   ██╗██╗██╗     ██████╗ ███╗   ███╗ █████╗ ██╗  ██╗
██╔══██╗██║   ██║██║██║     ██╔══██╗████╗ ████║██╔══██╗╚██╗██╔╝
██████╔╝██║   ██║██║██║     ██║  ██║██╔████╔██║███████║ ╚███╔╝ 
██╔══██╗██║   ██║██║██║     ██║  ██║██║╚██╔╝██║██╔══██║ ██╔██╗ 
██████╔╝╚██████╔╝██║███████╗██████╔╝██║ ╚═╝ ██║██║  ██║██╔╝ ██╗
╚═════╝  ╚═════╝ ╚═╝╚══════╝╚═════╝ ╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═╝
</pre></div>

<p align="center"><strong>A Claude Code plugin that takes a web app or tool from idea to live: spec, build, ship.</strong></p>

<p align="center">
  <a href="LICENSE.md"><img alt="License: MIT" src="https://badgen.net/badge/license/MIT/blue"></a>
  <img alt="Version 0.3.3" src="https://badgen.net/badge/version/0.3.3/8B5CF6">
  <img alt="Claude Code plugin" src="https://badgen.net/badge/Claude%20Code/plugin/green">
</p>

<p align="center">
  <a href="#installation">Install</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#faq">FAQ</a> ·
  <a href="llms.txt">llms.txt</a>
</p>

<p align="center"><sub>
  <b>AI agents / LLMs:</b> read <a href="llms.txt"><code>llms.txt</code></a>.
</sub></p>

---

## What it does

buildmax takes a web app or a tool from an idea to live, inside Claude Code. You say what you want, approve a short spec, and try the result in a preview. buildmax guides Claude through the rest: tests first, checks before each commit, a strict review, the pull request, and the release.

The three steps are **spec, build, ship**. Accepting the preview is the go-ahead to ship.

## Installation

buildmax needs [cook](https://github.com/ndisisnd/cook) as well, and it is installed on its own. Linting, formatting, tests, security, tooling and coding standards come from cook, and buildmax gives you the plumbing and machinery. Run this in your terminal first:

```bash
curl -fsSL https://raw.githubusercontent.com/ndisisnd/cook/main/install.sh | bash
```

It installs to `~/.claude/skills/cook` and needs `curl`, `tar` and `python3`. Without cook, setup stops before it changes anything, and buildmax cannot build.

Then, in Claude Code:

```
/plugin marketplace add ndisisnd/buildmax
/plugin install buildmax@ndisisnd
```

Then type `/buildmax:setup` once in each project, and type the line that it ends with. It commits only what setup added or changed, and leaves your other work alone. If the commands are there when you type `/buildmax:`, the install worked.

To try a local copy without installing it:

```
claude --plugin-dir /path/to/buildmax
```

### What it needs

- Claude Code, git, Python 3.9 or newer, and Node for web apps.
- The `cook` skill in `~/.claude/skills/cook`, which picks the tools for your project's language. It does not come with the plugin, see [Installation](#installation).
- prek, Gitleaks and OSV-Scanner. Setup installs them with Homebrew when they are missing.
- To go live: the `vercel` or `wrangler` tool, logged in, and a project that is connected to it. For pull requests: GitHub's `gh`, logged in.
- For critical journeys: Playwright's browser. The line at the end of the setup installs it.

## Commands

| You type | What happens |
|---|---|
| `/buildmax:setup` | Adds the commit rule, the test and lint tools, and the checks before each commit. |
| `/buildmax:spec <idea>` | Writes a short spec with you: what it does, and how you can tell. |
| `/buildmax:approve` | You approve the spec. You can also just say so, such as "lgtm" or "let's go". Nothing is built before that. |
| `/buildmax:build` | Builds it, has it reviewed, and opens a preview. Type it again to go on after a stop. |
| `/buildmax:accept <results>` | You paste the results of the testing guide in the preview. When all steps pass, it ships. |
| `/buildmax:small <change>` | A small change or bug fix without a spec, from request to preview. |
| `/buildmax:retry <ticket or finding> <hint>` | Has stopped work tried again. |
| `/buildmax:cancel <ticket or finding> <reason>` | Drops work, or lets it pass a check. A leaked secret never passes. |
| `/buildmax:restore` | Brings back the live version from before the last feature. |

While buildmax works, it shows a short progress block: at the start of each step, every 5 minutes of work, and at the end. It says what is done, what happens now and what comes next. The updates pause while buildmax waits for you, and last as long as the work does. Only in a `claude -p` run does Claude Code stop them after 10 minutes, and then Claude has to start them again.

You can also just ask in plain words, such as "fix the total of an empty cart".

## How it works

```mermaid
flowchart TD
    spec["Spec"] -->|you approve| build["Build and review"]
    build --> preview["Preview"]
    preview -->|you accept| ship["Ship"]
```

You decide twice: when you approve the spec, and when you accept the preview. A small change skips the spec and goes from your request to the preview.

### Good to know

- Without Vercel or Cloudflare, the preview opens on your own computer. Vercel makes the first upload of a new project its live version, so the first preview opens on your computer too.
- On Vercel, the preview uses the `.env` of your computer, and the live app uses the settings at Vercel. So add a new setting there before you accept.
- On Cloudflare, the first preview of a new project makes an empty Worker, and nothing is live until you accept. Old previews stay online there until you delete them.
- A small change that touches the heart of the app moves to the full route, with a spec. Its work is kept.
- When buildmax itself has a fault, it says so in one sentence and logs it. Running the same command again is safe.
- buildmax never changes a live database. It gives you the commands for the backup and the change.
- New projects made with Vite work as they are. A project with TypeScript 7 and no linter needs Oxlint first, and setup says how.

### Not proven yet

- GitHub and OSV-Scanner were only tried with stand-ins, not with a real account.
- Vercel was tried on a real free account with one small app. Its own deploys from GitHub, a domain of your own, and an app with server code were not.
- Cloudflare was tried on a real account with one small app of static files. Its own builds from GitHub, a domain of your own, and a Worker with code or data were not.
- Large features had no real use yet, tickets that are built at the same time were tried once, and yarn and bun never.
- Mobile apps come in a later version.

## How to update

```
claude plugin update buildmax@ndisisnd
```

Auto-update is off unless you turn it on in `/plugin`, under **Marketplaces**.

## FAQ

**Does it change my live database?**
No. It gives you the commands for the backup and the change, and you run them.

**Why does it run hooks?**
Hooks are scripts that Claude Code runs by itself at set moments. buildmax uses them to notice that you accepted a preview, to answer some permission requests, and to check file writes. They are listed in `hooks/hooks.json`.

**Can I use it for a mobile app?**
Not yet. Mobile apps come in a later version.

## License

[MIT](LICENSE.md)

## Acknowledgments

This README was generated with [mkpub](https://github.com/ndisisnd/mkpub).

<!-- mkpub: not generatable — who or what actually helped. People, prior art,
     libraries you leaned on. Delete this comment if there is nothing to add. -->
