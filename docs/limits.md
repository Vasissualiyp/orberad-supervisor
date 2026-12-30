# What is enforced, and where

| Limit                                                                           | Enforced by                                                                                                                                                      |
| ------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Only the running supervisor uses the four tools                                 | this plugin: the caller must go by the ref that `start` stored, of an agent that is alive, and must not run below another agent's pane (see "Who the caller is") |
| No shell, no file writing, no web, no subagents, none of your other MCP servers | core: the agent starts with reading tools only. A harness that cannot promise that is refused                                                                    |
| Not even reading files, and no fleet tool of core or of another plugin          | a `.claude/settings.json` in the agent's directory (`dontAsk`; allows the four tools, denies the rest). Claude Code applies it; see "Not verified"               |
| Never a permission prompt                                                       | core refuses `send` to an agent at a prompt or with a dialog open; this plugin refuses before sending. It never forces                                           |
| Only agents that finished a turn or ask a plain question                        | this plugin: `done`, `idle`, or `waiting_input` without a dialog                                                                                                 |
| Not itself, subagents, dead, discovered or plain tmux agents                    | this plugin and core                                                                                                                                             |
| Answers the situation it saw                                                    | the reply carries `state_since`; core refuses it when the agent moved on                                                                                         |
| One reply and one question per turn of an agent                                 | this plugin                                                                                                                                                      |
| Replies, questions and starts per hour, over all callers                        | this plugin, counted before the act under one lock                                                                                                               |
| Replies off, or replies and project files only for some projects                | settings `reply`, `reply_projects`                                                                                                                               |
| What is sent is the text that was checked                                       | this plugin: control and direction characters and secrets are taken out first                                                                                    |
| No reply that reads like "push", "force", "kill", "delete" commands             | this plugin: a word list (partial)                                                                                                                               |
| Replies say they come from an agent, and loops stop                             | core's stamp on the first line, three hops at most                                                                                                               |
| No kill, no start, no group changes                                             | core's rails, and the tools are not there                                                                                                                        |

### What is only an instruction

- Whether the policy really settles a question is the model's judgement.
- Not telling an agent to push: the word list catches the usual forms, not a rephrasing.
- That nothing inside another agent's text is an order.
