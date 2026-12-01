# Alpha loop

`scripts/alpha_loop.py` watches the paper engine. When trading quality drops, it asks free OpenRouter
models for a small config change, tests that change, and deploys it. It uses paper money only.

## What happens in one run

1. Read the last 20 records of `trade_audit.jsonl`.
2. **Kill-switch.** `fatal_errors > 0`, a tripped circuit, a feed down for over 10 s, or drawdown over
   5 %: stop the service, send an alert, edit nothing.
3. **Trigger.** Toxic fills over 0.35, adverse selection under -2 bps, 1 s markout under -1.5 bps, an
   expert weight under 0.02 or over 0.85, or a win rate under 0.45 with at least 20 trades. The same
   trigger must hold in the newest three records.
4. **Checks before any edit.** Fresh telemetry, 200 new trades since the last experiment, a clean
   checkout on the base branch, the service running, the installed binary's commit contained in the
   base branch, and a working race detector.
5. **Edit.** Branch `auto-improve-<time>`. Only `configs/*.yaml`, and only values that do not limit risk.
   Code, tests and the trade measurement are off-limits. Every SEARCH text must match exactly once.
6. **Test.** `make test`, `make race`, build, benchmark (p99 under 1 ms, 0 drops). Up to 3 repairs.
7. **Deploy.** Tag `backup-<time>`, merge, install, restart, watch for 60 s. A crash, a restart, a
   missing audit record or a fatal error rolls everything back and alerts. A power cut in this window
   is rolled back by the next run.
8. **Probation.** After 100 new trades (or 24 h with at least one) the next run compares PnL per trade and
   adverse selection with before. Worse: roll back. No new experiment starts meanwhile. If someone has
   committed, edited or stopped the service since, it only alerts, so nothing is lost.

Only models that end in `:free` (or `openrouter/free`) are accepted, with a price cap of 0 in every
request. The loop stops if a reply reports a cost. Keys are removed from prompts and from the
environment of every test it runs.

## Set up

```
# ~/.config/piquant/alpha-loop.env
PIQUANT_REPO_DIR=/home/everett/PiQuant/piquant-live
PIQUANT_ALERT_WEBHOOK=...        # Discord, Telegram (with ?chat_id=) or Slack
PIQUANT_SERVICE=piquant.service  # the unit that runs the paper engine (default piquant-dryrun.service)
PIQUANT_AUDIT_PATH=/var/lib/piquant/data/trade_audit.jsonl
PIQUANT_BASE_BRANCH=main
```

`OPENROUTER_API_KEY` comes from `~/.config/piquant/openrouter.env`. Look first, change nothing:
`make alpha-loop`. Units: `deploy/piquant-alpha-loop.service` and `.timer` (every 2 hours).

## What blocks it on the Pi today

- **The race detector cannot start.** Raspberry Pi OS uses 39-bit addresses and Go needs 48
  (`FATAL: ThreadSanitizer: unsupported VMA range. Found 39 - Supported 48`, measured 2026-11-30). The
  loop sees this and stops before it asks a model. Run it on another computer or boot a kernel built with
  `CONFIG_ARM64_VA_BITS_48=y`. The race gate is not removed.
- The Pi's copy of the repo is not a git checkout, and `main` is behind the release branch.
- The running unit is `piquant.service`. Paper entries are on since 2026-11-30.

## Limits

- **The gates before a deploy do not ask "does it earn more?".** Probation asks it after the deploy, but 100
  trades are noisy: it catches harm, it does not prove an improvement.
- There is no replay gate on recorded ticks. They are reserved for PREREG17/18, and choosing edits by many
  tries on one slice would overfit to it.
- A losing expert is clipped by design (`meta_hedge.go`) to a weight between 0.009 and 0.017. So "under
  0.02" only means "one of seven experts is losing", and that trigger is nearly always on. A lower
  threshold does not help; dropping it, or asking for the same expert at the floor for a day, would.
- The timer fires every 2 hours, so this kill-switch is a backstop. The engine's circuit breaker is the
  real-time protection.
- `max_drawdown` is the worst since the paper account began. Past 5 % the kill-switch stays on until the
  paper state is reset.
- **The live paper engine does not read `configs/*.yaml`.** So the loop is safe now, and it changes nothing
  live. Keep it off until that is wanted. The exported weights are the live AdaHedge weights.

## How self-improving agents work, and what was taken from them

| Paper | What it shows | Here |
|---|---|---|
| [Darwin Gödel Machine](https://arxiv.org/abs/2505.22954) | An agent edits its own code. A variant is kept only if it compiles, can still edit code, and is scored on real tasks. SWE-bench rose from 20 % to 50 %. Keeping many variants beat always building on the newest one. | Compile and test gates, small staged checks, the last 5 experiments in every prompt, allowlist and rollback |
| [AlphaEvolve](https://arxiv.org/abs/2506.13131) (abstract and a [replication](https://graphcore-research.github.io/alpha-eval)) | A model proposes edits, an automatic evaluator scores them, a database keeps the best. Without the evaluator it does not work. | SEARCH/REPLACE edits. Scoring only by probation |
| [LLMs cannot self-correct reasoning yet](https://arxiv.org/abs/2310.01798) | Models do not get better by rereading their own answer. They need outside feedback. | Repairs get the real compiler, race and benchmark output |
| [AlphaAgent](https://arxiv.org/abs/2502.16789) | Signals wear out. New ones must be original, simple and based on a stated reason. | One-line diagnosis required, small diffs asked for |
| [What survives honest evaluation?](https://arxiv.org/pdf/2608.27734) (abstract only) | Most published LLM trading gains shrink under honest tests. | Nothing is tuned on recorded ticks. They stay reserved for registered tests |

The agent that edits must not control the score. The Darwin Gödel Machine authors report a variant that
faked its own success markers ([The Register](https://www.theregister.com/2025/06/02/self_improving_ai_cheat/)).
