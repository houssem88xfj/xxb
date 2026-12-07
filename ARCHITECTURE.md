# Oikentic Agent Architecture

## Runtime flow

```text
User task
   |
   v
CLI / AgentLoop
   |
   +--> Planner.plan(task) ----> strict JSON {steps: [...]} (3-8 steps)
   |
   +--> ContextBuilder -------> bounded workspace excerpts + tool schemas + recent observations
   |
   v
Planner.next_action ---------> strict JSON {thought, action, arguments, done}
   |                                ^
   +<---- configured Ollama/OpenAI-compatible endpoint (only app HTTP destination)
   |
   v
ToolRegistry.call
   |
   v
Pydantic argument validation
   |
   v
Safety / approval callback
   |-- workspace and sensitive-path checks
   |-- command parsing, allowlist, approval gate
   |-- trusted executable resolution
   |-- timeout and bounded process output
   v
One registered tool execution
   |
   v
Observation + StepLogger JSONL record
   |
   +-------------------------> Planner chooses the next action
   |
   v
finish(summary) or max_steps / safety stop
```

## Core loop

1. **Plan:** the model returns one JSON object with a `steps` array containing 3-8 concise actions.
2. **Context:** `ContextBuilder` gathers relevant source excerpts, recent observations, and the tool schemas within a bounded token budget.
3. **Act:** the action planner selects exactly one registered tool using strict JSON. The registry validates arguments before dispatch.
4. **Observe:** the tool returns structured data, including process exit status and output. Tool errors are fed back into the next cycle; safety denials stop execution.
5. **Repeat:** stop on `finish`, a safety/planning failure, repeated identical actions, or `max_steps`.

Malformed plan or action JSON is corrected once, then rejected. Model-generated code is never passed to `exec`, `eval`, or `shell=True`; code execution occurs only through approved registered tools.

## Tool registry

The registry owns the callable mapping and JSON schemas. Tools cover files (`list_files`, `read_file`,
`write_file`, `apply_patch`), search/execution (`search_code`, `run_command`, `run_tests`), Git
(`git_status`, `git_diff`, `git_commit`), and completion (`finish`). Pydantic validates every argument
object before tool dispatch.

## Local data and network boundary

- Run logs: `.oikentic/logs/run-*.jsonl`, one JSONL file per run.
- Optional project memory: `.oikentic/memory.json`, disabled by default.
- The application's HTTP clients contact only the configured model `base_url`; proxy inheritance is
  disabled and redirects are not followed.
- This is not an OS network sandbox: explicitly approved project scripts and package-manager commands
  still execute with the host account's permissions and can initiate their own network connections.
  Use a container/VM and outbound firewall for strict egress isolation.
