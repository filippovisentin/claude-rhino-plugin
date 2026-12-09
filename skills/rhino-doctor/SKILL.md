---
name: rhino-doctor
description: Diagnose and fix the connection between Claude and Rhino 8 or 9. Use when Rhino MCP tools fail, time out, or are missing, when errors mention port 10500, "Could not connect to Rhino", "Invalid response frame length", "mcpstart", or when the user asks to connect Claude to Rhino or Grasshopper.
---

# Rhino doctor

This plugin runs McNeel's `rhino-mcp-router` (from the **Rhino-MCP-Platform** package) as the `rhino` MCP server. The router talks to Rhino over HTTP on `localhost:10500` and can adopt a running Rhino or spawn one.

## 1. Run the doctor

```bash
node "${CLAUDE_PLUGIN_ROOT}/scripts/doctor.mjs"
```

Each line is `OK`, `WARN` or `FAIL`. Fix the first `FAIL` before looking at the rest.

## 2. Fixes by check

| Check | Problem | Fix |
|---|---|---|
| `node` | Node older than 18 | Install a current Node.js LTS. |
| `package` | Rhino-MCP-Platform missing | In Rhino run `_PackageManager`, install **Rhino-MCP-Platform**, restart Rhino. |
| `router` | No router executable | Reinstall the package, or set `RHINO_MCP_ROUTER` to the full path of `rhino-mcp-router(.exe)`. |
| `config` | Another Rhino MCP entry (often `uvx rhinomcp`) | That is the community plugin, which speaks a different protocol on the same port. Ask the user before removing it: `claude mcp remove <name> -s user` for `user:` lines, `-s local` (run in that project) for `local (project …)` lines, `-s project` for `project (….mcp.json)` lines. |
| `mcp` | Timeout, error response, or "cannot start router" | Run the router path from the doctor output by hand and read its stderr. An error response usually means the Rhino-MCP-Platform package and router versions differ: update the package and restart Rhino. |
| `rhino` | `no running Rhino found` | Start Rhino 8. The router can also start one through its `spawn_slot` tool. |
| `rhino` | `Rhino is running (pid …) but its MCP server is not started` | Rhino is open but its RhinoAI MCP listener is off, so the router lists no slot and tool calls end in `startup_timeout`. Ask the user to type `MCPStart` in Rhino's command line, and to turn on **Load MCP server at startup** in the RhinoAI settings so it starts with Rhino. Don't spawn a second Rhino. |
| `detector` | INFO: `not installed (optional)` | Optional: everything else works without it. To add the facade detector, run `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"` (Windows with an NVIDIA GPU; `--cpu` for a PC without one). It needs `uv`, `gh` signed in with access to the private weights repository `filippovisentin/claude-rhino-models` (studio members only), and about 8 GB free. Only the photo tools (rectify, crop, overlay, photo3d): `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs" --tools`, about 150 MB, no GPU, no models. |
| `detector` | WARN: `setup not finished` | The setup was interrupted. Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"` again: it skips what is done. |
| `detector` | WARN: `models X < Y` | The plugin asks for newer models. Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"` again: it downloads only the new weights. |
| `detector` | FAIL: `… sha256 mismatch` | A model file differs from `models.json` (corrupted or replaced). Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"` again; it downloads and checks it anew. |
| `detector` | FAIL: `python … does not start` | The detector's Python is broken. Run `node "${CLAUDE_PLUGIN_ROOT}/scripts/setup.mjs"` again: it rebuilds the venv under `%LOCALAPPDATA%\claude-rhino`. |
| `detector` | WARN: `gpu not available, running on CPU` | The detector still works, about 0.4 s per photo. For the GPU: update the NVIDIA driver (570 or newer) and restart; a `--cpu` install stays on the CPU until the setup is run without `--cpu`. |
| `detector` | Setup stops at `prereqs` | Follow its message: install the NVIDIA driver or use `--cpu`; install `uv`; `gh auth login`; ask to be added to the repository; free disk space. |
| `detector` | INFO: `using repo data/` or `using RHINO_FACADE_…` | Development PC or a manual override: nothing to fix. |

## Symptom: Rhino 9

The router targets Rhino 8 by default. For Rhino 9 set `RHINO_MCP_VERSION=9` in the environment that starts the client (the launcher passes McNeel's `-v 9` to the router; an explicit `-v` in the server's arguments wins). Rhino 9 ships the MCP plugin built in rather than as a package: when the doctor finds no router in the packages folder on a Rhino 9 PC, set `RHINO_MCP_ROUTER` to the `rhino-mcp-router` executable of that install. Grasshopper 2 tools need Rhino 9.

## Symptom: the model was built, but the user does not see it

Several Rhino windows were open and the work went to another one, or to a second Rhino the router started (after `_-Open`, or when the first one did not answer). Call `list_slots` and `get_context`, compare the object count and layers with the window the user is looking at, and build again with that slot. Close the extra Rhino only with the user's consent: it may hold the file open.

## Symptom: "Invalid response frame length 1213486160"

1213486160 is the bytes `HTTP` read as a length prefix. A socket-based client (the community `rhinomcp`) is talking to the HTTP server of Rhino-MCP-Platform. Remove or rename the conflicting entry. Running `MCPStart` will not help here: the listener is already up, and the client speaks the wrong protocol to it.

## Symptom: viewport image arrives as JSON text, or "exceeds maximum allowed tokens"

The router nests the image inside a text block. The plugin's launcher unwraps it, so this means the running `rhino` server predates plugin 0.2.0 or `RHINO_MCP_RAW=1` is set. Ask the user to start a new session. As a stopgap, capture to a file inside Rhino with `run_python` (`Rhino.Display.ViewCapture` → `bitmap.Save(path)`) and read that file.

## Symptom: the open document has unsaved work, or Rhino closes during `run_python`

- Unsaved document: do not clear or reuse it. Start a second Rhino with `spawn_slot` and pass its slot id to every call.
- "slot was closed" during a call: start a new slot, re-run the build script and save after each heavy step.

## 3. Confirm

After changing MCP config, the user must start a new Claude session. Then call the `rhino` server's `list_slots` and `get_context` tools: they are read-only and confirm the live document.
