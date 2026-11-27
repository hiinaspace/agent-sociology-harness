# vLLM on the GPU host for the `openai` backend

`vllm-serve.sh` serves one open model through vLLM's OpenAI-compatible server on the GPU host, so
the harness (`backend: openai`, `harness/backend_openai.py`) can run agents against it from the dev host
or anywhere on the LAN. **Nothing here has been run.** The script and this page were written
without access to the GPU host's GPU; the backend itself was only tested against a scripted mock server.
Treat every step below as "to be verified by the operator" until a first real run settles it.

## The GPU is shared

The GPU host's GPU is not ours alone:

- **VR runs 20:00-23:00** (Monado/WiVRn/SteamVR). The script refuses to start if
  `pgrep -f 'monado-service|wivrn-server|vrserver|vrcompositor|vrmonitor'` finds anything.
  It checks only at start. **Stop the server yourself before VR starts**; nothing stops it for you.
- **Sprint jobs hold `/tmp/gpu.lock`** (set `GPU_LOCK` to use another path). The script takes the same lock (`flock -n`, held for
  as long as vLLM and its workers live) and exits with code 75 and a message if it is already
  held. A server you leave running therefore also keeps sprint jobs off the GPU.
- The desktop uses some VRAM. `-g` (`--gpu-memory-utilization`) is the fraction of the card vLLM
  may claim; lower it if the desktop or anything else needs room.

Exit codes: 64 bad arguments, 69 a required tool is missing (vLLM, `pgrep`, `flock`), 75 refused
(VR running, or GPU lock held).

## Coordination rules (2026-10-21, from the owner's coordinating session)

`mech` (agentic-3d-modeling) and the avatar thread's Unity tests also queue on
`/tmp/gpu.lock`, so a server that holds it all night starves them.

- **Fixed window.** Bring the server up for a stated window (a smoke test is ≤ 30 min), or
  between sweep batches, never "until done". Stop by 08:15.
- **Log lock take and release** (time, holder, purpose) in the project's `docs/round-log.md`.
- **Run it in a tmux session you own** (e.g. `tmux new -s vllm-agentsoc`). Stop it with
  `tmux kill-session -t vllm-agentsoc` or by the PID the script printed, never by process name.
- **Leave VRAM for small-lock users.** Prefer a quantised model so `-g` can stay low:
  `Qwen/Qwen3-8B-FP8` or an AWQ build (about 9 GB of weights) with `-g 0.5` and `-l 16384`.
  fp16 Qwen3-8B (about 16 GB of weights) needs `-g` ≥ 0.8 on the 24 GB 4090 and would crowd
  everyone else out.
- **Disk:** the GPU host `/home` was 91% full on 2026-10-21 (66 GB free); check before downloading.
- **Ask first:** S reportedly told threads to hold off GPU work on 2026-10-21; get his
  OK before each bring-up.

## Working recipe (verified 2026-10-22 on the GPU host, vLLM 0.32.0, Qwen3-8B-FP8)

`vllm-serve.sh` takes `flock -n /tmp/gpu.lock` itself, so it cannot run under
the owner's GPU queue wrapper `gpu-run`, which already holds the lock. Under gpu-run, call vLLM directly:

```
# on the dev host; venv built with `uv venv ~/venvs/vllm --python 3.12 && uv pip install vllm`
ssh gpu-host 'tmux new -d -s vllm-agentsoc "$HOME/bin/gpu-run --wait --mem 20G -- \
  timeout --signal=INT 55m nix shell nixpkgs#gcc -c env \
  TRITON_LIBCUDA_PATH=/run/opengl-driver/lib VLLM_USE_FLASHINFER_SAMPLER=0 \
  $HOME/venvs/vllm/bin/vllm serve Qwen/Qwen3-8B-FP8 --host <gpu-host-ip> --port 8000 \
  --gpu-memory-utilization 0.6 --max-model-len 16384 --enable-auto-tool-choice \
  --tool-call-parser hermes --reasoning-parser qwen3 2>&1 | tee -a <log>"'
ssh -N -L 18000:<gpu-host-ip>:8000 gpu-host   # the GPU host's firewall blocks 8000 from the dev host
```

NixOS fixes, each found by a failed start: Triton runs `/sbin/ldconfig` (absent) to find
libcuda, so set `TRITON_LIBCUDA_PATH`; Triton compiles a C stub, so provide gcc via
`nix shell`; FlashInfer's sampler JIT needs `nvcc` (absent), so set
`VLLM_USE_FLASHINFER_SAMPLER=0`; at `-g 0.5` the KV cache (0.88 GiB) was too small for a 16k
context, while 0.6 works (the server holds about 14 GB; the desktop uses about 1.7 GB).

**Stopping:** `tmux kill-session` does NOT stop it. gpu-run's systemd scope survives, keeps
the GPU and the lock, and the wrapper never logs its end line. Send SIGINT to the `vllm serve`
PID (child of the `timeout` process that holds the lock; find it with
`lslocks | grep gpu.lock` and `ps --forest`), check `nvidia-smi` and `lslocks`, and append an
end line to `/tmp/gpu-run.log` if the wrapper didn't. Also, never put the VR process names in
the same ssh command that launches gpu-run: its `pgrep -f` VR check matches your own shell and
refuses to start.

Smoke result (2 runs × 2 agents, not data): the backend works end to end. Qwen3-8B is a weak
agent here (5–10 tool calls; one agent spent its whole 4,096-token budget thinking).

## vLLM has to be provided (TODO: operator verifies)

No install method is assumed. The script runs `$VLLM_CMD serve <model> ...`; `VLLM_CMD` defaults
to `vllm` when that is on PATH, otherwise set it, for example:

```
VLLM_CMD='uvx vllm'                       # untested
VLLM_CMD=~/venvs/vllm/bin/vllm            # a venv you built (uv venv + uv pip install vllm)
VLLM_CMD=~/bin/vllm-in-nix-shell          # your own wrapper script around nix-shell
```

`VLLM_CMD` is split on spaces, so it cannot hold a quoted `nix-shell --run '...'`; put that in a
wrapper script and point `VLLM_CMD` at it.

TODO(operator): confirm on the GPU host, once, before relying on it:

1. which way of providing vLLM works on this NixOS box (CUDA libraries, `nix-ld`), and the version;
2. `vllm serve --help` lists `--enable-auto-tool-choice` and `--tool-call-parser hermes` (they
   exist in vLLM generally; the pairing with your model is what matters);
3. that Qwen/Qwen3-8B fits in the VRAM you can spare at the chosen `-g` and `-l`.

## Start

On the GPU host, in tmux (so it survives the shell):

```
cd ~/code/agent-sociology
harness/gpu-host/vllm-serve.sh -n                     # dry run: checks, lock, prints the command
harness/gpu-host/vllm-serve.sh -m Qwen/Qwen3-8B -p 8000 -g 0.85 -l 32768
```

Options: `-m` model (default `$VLLM_MODEL` or `Qwen/Qwen3-8B`), `-p` port (default 8000), `-g`
GPU fraction (default 0.85), `-H` bind address (default the GPU host's LAN address from the default
route; never `0.0.0.0`), `-l` `--max-model-len`, `-n` dry run, and `-- <args>` passes anything
else to vLLM (for example `-- --reasoning-parser qwen3`).

Check it from the dev host once it logs that startup is complete:

```
curl -s http://gpu-host:8000/v1/models        # use the GPU host's LAN name or address
```

## Stop

`Ctrl-C` in the tmux pane, or `kill <pid>` of the `vllm serve` process (find it with
`pgrep -af 'vllm serve'`). The lock is released when the process and its workers exit; confirm
with `fuser -v /tmp/gpu.lock` (no output means free). Stop it before 20:00.

## Use it from the harness

```yaml
backend: openai
model: Qwen/Qwen3-8B            # label for ledger/estimates; also the model id sent by default
openai:
  base_url: http://gpu-host:8000/v1
  # model: Qwen/Qwen3-8B        # only if the served name differs from `model`
  # api_key_env: VLLM_API_KEY   # the NAME of an env var; keys never go in a config
  temperature: 0.6
  max_tokens: 4096
  max_steps: 60                 # model calls per agent turn 1 (hit => subtype error_max_turns)
  timeout_s: 300                # per HTTP request; one that outlives it ends turn 1 as DATA
                                # (terminal_reason timeout_turn1, status.timeout_kind request)
```

The harness side needs no Claude quota and no `claude` executable. The slot cap (`cap`) is the
number of concurrent agents; vLLM batches them, so the limit that matters is KV-cache memory
(`-g` and `-l`).

## Things that will bite (unverified)

What each ending makes of a run (DATA is recorded and never re-queued; INVALID is a serving fault,
re-queued twice and then excluded):

| What happened | terminal_reason | Run |
| --- | --- | --- |
| reply with no tool calls | `completed` | data |
| reply with no tool calls but raw `<tool_call>` / `<function=` text | `tool_markup_unparsed` | INVALID |
| reply cut off by `max_tokens` (finish_reason `length`), no tool calls | `output_truncated_turn1` (empty note, probe still runs) | data |
| `max_steps` calls without a final reply | `max_steps_turn1` (probe still runs) | data |
| context window full mid-run (HTTP 400 naming the context length) | `context_exceeded_turn1` (no probe) | data |
| the same 400 on the first call (briefing does not fit) | `api_error` | INVALID |
| turn wall-clock cap, or one request outliving `timeout_s` | `timeout_turn1` (no probe) | data |
| connect failure, connect timeout, HTTP 5xx, any other 400, malformed body | `api_error` | INVALID |

- **Tool calling is the server's job.** The harness sends `tools` with `tool_choice: auto` and
  expects `message.tool_calls`. If the model/parser pair does not produce them, raw `<tool_call>`
  text comes back in the content; that ends the agent as INVALID `tool_markup_unparsed` instead of
  passing as a handoff note. Check the first `calls.jsonl` of a smoke run before a sweep.
- **Thinking models.** Qwen3 thinks by default. `<think>...</think>` in the content is split off
  into `thinking` blocks and never reaches the handoff note, but it costs tokens and wall clock.
  With `--reasoning-parser` the server splits it itself (`reasoning_content`), which the harness
  also handles. A reply cut off by `max_tokens` is never taken as a note, because it may be
  reasoning (some templates open `<think>` themselves, leaving no tag): with `max_tokens: 4096` and
  thinking left on, expect some `output_truncated_turn1` agents. Raise `max_tokens`, or turn
  thinking off in the chat template, if they are common.
- **Context length.** A 30k-character tool output is roughly 8-10k tokens; an 8B model with a
  32k window overflows within a handful of steps (start vLLM with `-l 32768` or more). Overflow
  ends turn 1 as data (`context_exceeded_turn1`, no probe); it is not retried. Only a 400 whose
  body says "maximum context length", "context_length_exceeded", "maximum input length" or
  "maximum model length" counts; the wording is a guess about vLLM, so check what your version
  says. Any other 400 is a serving fault.
- **Runaway commands.** Bash output is read in bounded memory; a command that prints more than
  8 MiB is killed (`bash_output_kills` in status.json), one that runs past `bash_timeout_s` is
  killed too (`bash_timeouts`).
- **The LAN endpoint is unauthenticated** unless you set `VLLM_API_KEY` for the server and
  `api_key_env` for the client. Hosts on that LAN are trusted; do not expose the port further.
