# orberad-supervisor

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

One agent that watches your other agents. It answers the routine questions your written policy settles
and brings everything else to you. A plugin of
[Orberad](https://github.com/Vasissualiyp/orberad).

![orberad supervisor start and status: the supervisor runs, one reply sent, one question for you](docs/screenshots/status.png)

The picture was made with a stand-in harness (`readfake`) and made-up agents, not with a real model.

## What it does

- Starts one agent, the supervisor, when you say so. It can only read, and acts through four tools of
  this plugin that carry hard limits.
- With `reply = true` it answers agents that finished a turn or asked a plain question, as your policy
  says. It never answers a permission prompt.
- Everything else reaches you as a note.
- You write the policy in plain sentences, in one Markdown file.

## What you need

- Orberad, interface 1.13 or newer (below 2).
- Required plugin: [orberad-triage](https://github.com/Vasissualiyp/orberad-triage). The supervisor is told its
  flags. Without it this plugin is not loaded.
- A harness that can be started with reading tools only. Today that is Claude Code; core refuses others.
- To run it on another machine (the setting `host`): both plugins installed there, and `enabled = true` in that
  machine's config too. Its own settings and policy file are the ones that count.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad) and check it with `orberad doctor`.
2. Add both plugins, triage first. Each shows what it declares and asks before it installs:

   ```
   orberad plugin add https://github.com/Vasissualiyp/orberad-triage
   orberad plugin add https://github.com/Vasissualiyp/orberad-supervisor
   ```

3. Switch it on in `~/.config/orberad/config.toml`:

   ```toml
   [plugins.supervisor]
   enabled = true
   reply = false        # true: it may answer agents; false: it only asks you
   ```

4. If the web server runs, `orberad web restart`.
5. Start it with `orberad supervisor start`. Nothing starts by itself.
6. See that it works: `orberad supervisor status` says `running`. Claude Code may first show its
   folder-trust dialog; answer it on the agent's page or with `orberad answer`.

**From a checkout** instead of step 2:

```toml
[plugins]
paths = ["~/src/orberad-triage", "~/src/orberad-supervisor"]
```

**Update, switch off, remove** (restart the web server after each). Stop the supervisor first:

```
orberad supervisor stop
orberad plugin update supervisor
orberad plugin disable supervisor     # back on: orberad plugin enable supervisor
orberad plugin remove supervisor      # --purge also deletes its state and settings
```

## Use it

`orberad supervisor start | stop | status | feed`, each with `--json`.

```
$ orberad supervisor start
supervisor started: box1/claude-4f2a9c01d7e3 (lynx), kind claude, model default
policy: ~/.config/orberad/supervisor/policy.md (starter written: edit it, the supervisor rereads it)
It may show Claude's folder-trust dialog first: answer it with `orberad answer lynx` or on the agent's page.

$ orberad supervisor status
supervisor: running  box1/claude-4f2a9c01d7e3 (lynx)  idle 4m  kind claude  model default
policy: ~/.config/orberad/supervisor/policy.md (changed 3d ago)
replies in the last hour: 2 of 20 · escalations open: 1
  09:15  finch  open    It asks whether to rename the module.
```

`start` and `stop` are for a person: inside an agent they are refused. `feed` shows what the supervisor would be told,
without marking it as seen (`--timeout` 0-50 seconds), also while the plugin is off. `feed --take` is the supervisor's
own.

With `host` set, `start`, `stop` and `status` ask that machine, and fail while it does not answer, also after `host` was
changed: a supervisor may still run there. If the machine is gone for good, remove
`<state>/plugins/supervisor/state.json` here.

## The policy

`<config>/supervisor/policy.md` (or the setting `policy_file`). `start` writes a short starter only when the file is
missing and never changes it afterwards. The supervisor gets it with the feed, and again whenever you change it.
Plain sentences work best. The starter tells it to answer only what a project's own instructions answer and to bring
every decision to you.

## Settings

All of them are **config.toml only**: the web page shows them and cannot change them. They are read again from the
config files before every start and every tool call, so switching something off holds at once, also for a supervisor
that runs. A config file that cannot be read switches everything off.

While `enabled` is false, a supervisor that still runs is told nothing: its feed gives no agent's text, no change and no
policy, marks nothing as seen, and waits its whole time (45 seconds, unless it asks for less) before it says so. The
model still makes a call each time; `orberad supervisor stop` ends that.

| Key                    | Default | Class            | Meaning                                                                                                                  |
| ---------------------- | ------- | ---------------- | ------------------------------------------------------------------------------------------------------------------------ |
| `enabled`              | `false` | config.toml only | `false`: no start, and replies, questions and project files are refused                                                  |
| `reply`                | `false` | config.toml only | `true`: it may answer agents                                                                                             |
| `kind`                 | `""`    | config.toml only | harness kind; `""` = core's `[agents] default_kind`                                                                      |
| `model`                | `""`    | config.toml only | model; `""` = the harness's default                                                                                      |
| `host`                 | `""`    | config.toml only | machine it runs on; `""` = this one                                                                                      |
| `policy_file`          | `""`    | config.toml only | `""` = `<config>/supervisor/policy.md`; `~/` needs HOME                                                                  |
| `reply_projects`       | `[]`    | config.toml only | globs on the project of an agent; empty = all. Limits replies and `supervisor_project`, not the feed or questions to you |
| `replies_per_hour`     | `20`    | config.toml only | 0-200                                                                                                                    |
| `escalations_per_hour` | `10`    | config.toml only | 0-100                                                                                                                    |
| `starts_per_hour`      | `3`     | config.toml only | 0-20                                                                                                                     |

A value of the wrong type never allows more: a switch is off, a cap is 0, a list of projects allows none.

## Privacy and security

The limits, and which part of the program enforces each: [docs/limits.md](docs/limits.md). In short: the
supervisor has no shell, writes no file, answers no permission prompt, kills and starts nothing, and its
replies and questions are capped per hour.

- **What the supervisor reads** goes to its model provider, like any agent you start: the policy, the titles, tasks,
  questions and last words of your other agents, triage's flags, and README.md, CLAUDE.md or AGENTS.md of a project it
  asks for. Secrets that core recognises are removed first. The plugin itself sends nothing anywhere.
- **Hostile text.** Agents write what the supervisor reads. Their words are kept under `agent_text`, one JSON string
  each, cut to a length, without control or direction characters. A project file is read only if it is a regular file
  inside the project after resolving links, and not one of core's secret file names. Your home directory and what is
  above it are never taken for a project, also when they are a git checkout.
- **The feed covers every agent** that core shows, of all your machines. `reply_projects` does not narrow it.
- **The worst a fooled supervisor can do** with `reply = true` and the default caps: send up to 20 stamped, word-filtered replies an
  hour, one per turn, to agents that finished a turn or asked a plain question (each still asks you for every
  permission), and raise up to 10 notes an hour. With `reply = false`, the default, it can only raise notes. A note's title is built by the plugin; its one line is marked
  `supervisor:`.
- **Who the caller is.** Core names the calling agent by `ORBERAD_AGENT`, which does not prove it. This plugin also looks
  at the processes above the caller (where there is a `/proc`): an agent that takes the supervisor's name in its own
  shell is refused, and one that drops its name to pass for a person can neither start nor stop the supervisor. That is
  a hurdle, not a wall. A program of your user can have another program start the call, and can write this plugin's
  state or your `config.toml` directly.
  What holds for whoever calls: the caps, counted per plugin and not per caller, one reply and one question per turn,
  the word list, the stamp, and no permission prompt answered. Such a program gains little that its own `orberad send` does
  not allow. It could read the policy and the feed, take changes so that the supervisor misses them, use up the caps,
  raise notes in the supervisor's name, or stop it.
- **Stored** in `<state>/plugins/supervisor/`, private to you: the ref of the supervisor, what it has seen (refs,
  states, flag names), times of replies and starts, its questions to you (7 days), and its directory. During a start also
  a random token, by which the agent is found again when the start was cut off.
- **Notes** reach you as core delivers them (page and push); they are also listed by `status`. A note raised while the
  web server does not run is not pushed later.

## Limits and what is not verified

No real model was run. Untested with a real Claude Code: its folder-trust dialog at the first start, whether it applies
the agent directory's `.claude/settings.json` (if it does not, it asks you before using a tool), whether it loads
CLAUDE.md files of directories above its own, and how well a model follows the instructions. A supervisor on a second
machine was tested only with the node operations on one machine.

## For other plugins

Journal events, with the agent's ref as scope: `supervisor.started` and `supervisor.stopped` (`ref`),
`supervisor.replied` (`ref`), `supervisor.escalated` (`ref`, `id`). The note is `notify.request` of the kind
`supervisor.asks`. Node operations: `supervisor.start`, `supervisor.stop`, `supervisor.status`.

## Development

With core installed with its `[dev]` extra in the current environment:

```
python -m pytest                      # needs tmux; browser tests are skipped without Playwright
scripts/check full                    # lint and every test; PYTHON names another interpreter
orberad plugin check .
```

The browser tests need Playwright's browsers (in core's repository, `nix develop` provides them). They write pictures
to `test-results/shots/`. The tests carry their own stand-ins for the triage plugin and for a harness, run no model,
and use temporary homes only.

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
