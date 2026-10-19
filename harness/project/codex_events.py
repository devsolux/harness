"""Render Codex `exec --json` event streams for evidence: trajectory text and final message.

Kept from the former research substrate because native validation records a bounded,
redacted trajectory and the assistant's final message for every Codex rollout. Pure
parsing: no process is started and no file outside the given events path is read.
"""

from __future__ import annotations

import json
from pathlib import Path

_TRUNC_FMT = "…(+{n} chars — render truncation)"
_AGENTS_MD_TITLE = "# AGENTS.md instructions"


def _clip(s, n: int) -> str:
    s = "" if s is None else str(s)
    s = s.replace("\x00", "")
    if n <= 0 or len(s) <= n:
        return s
    return s[:n] + _TRUNC_FMT.format(n=len(s) - n)


def _text_of(obj) -> str:
    """Best-effort text extraction from a message-ish payload (str, .text, content list)."""
    if obj is None:
        return ""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        for k in ("text", "message", "content", "summary"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                return v
            if isinstance(v, (list, dict)):
                t = _text_of(v)
                if t.strip():
                    return t
        return ""
    if isinstance(obj, list):
        return "\n".join(t for t in (_text_of(x) for x in obj) if t.strip())
    return ""


def parse_items(path: Path) -> list[dict]:
    """Read the exec --json stream (junk tolerated), in stream order, thread-items deduped
    by .item.id: last state wins, first-appearance position kept."""
    try:
        raw = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        return [{"type": "_read_error", "message": str(e)}]
    raw = raw.replace("\x00", "")

    events: list[dict] = []
    by_id: dict[str, int] = {}
    for ln in raw.splitlines():
        ln = ln.strip()

        if not (ln.startswith('{"type":') or ln.startswith('{"timestamp":')):
            continue
        try:
            ev = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        item = ev.get("item")
        iid = item.get("id") if isinstance(item, dict) else None
        if iid is not None:
            if iid in by_id:
                events[by_id[iid]] = ev
                continue
            by_id[iid] = len(events)
        events.append(ev)
    return events


def _render_item(item: dict, lines: list[str], obs_trunc: int, args_trunc: int) -> None:
    itype = item.get("type", "")

    if itype == "command_execution":
        cmd = _clip(item.get("command"), args_trunc)
        lines.append(f"[ACTION] shell: {cmd}")
        status = item.get("status")
        exit_code = item.get("exit_code")
        failed = status == "failed" or (exit_code not in (None, 0))
        obs = _clip(item.get("aggregated_output"), obs_trunc)
        suffix = "" if exit_code in (None, 0) else f" | exit_code={exit_code}"
        if status == "in_progress" and not obs:
            obs = "(no output captured — command still in_progress at end of stream)"
        lines.append(f"[OBSERVATION{' ERROR' if failed else ''}] {obs}{suffix}")
        return

    if itype == "file_change":
        raw_changes = item.get("changes")
        changes = raw_changes if isinstance(raw_changes, list) else []
        shown = ", ".join(
            f"{_clip(change.get('path'), 300)} ({change.get('kind', 'change')})"
            for change in changes[:20]
            if isinstance(change, dict)
        )
        failed = item.get("status") == "failed"
        lines.append(f"[ACTION] edit files: {shown or '(unnamed change)'}")
        lines.append(f"[OBSERVATION{' ERROR' if failed else ''}] {item.get('status') or 'applied'}")
        return

    if itype == "agent_message":
        txt = item.get("text")
        if isinstance(txt, str) and txt.strip():
            lines.append(f"[ASSISTANT] {_clip(txt, obs_trunc)}")
        return

    if itype == "reasoning":
        txt = _text_of(item)
        if txt.strip():
            lines.append(f"[REASONING] {_clip(txt, obs_trunc)}")
        return

    if itype == "todo_list":
        rows = item.get("items") or []
        if isinstance(rows, list) and rows:
            plan = " | ".join(
                f"[{'x' if r.get('completed') else ' '}] {_clip(r.get('text'), 200)}"
                for r in rows
                if isinstance(r, dict)
            )
            lines.append(f"[ASSISTANT] plan: {plan}")
        return

    if itype == "error":
        lines.append(f"[HARNESS] {_clip(item.get('message'), 1000)}")
        return

    if itype in ("user_message", "message"):
        txt = _text_of(item)
        if txt.lstrip().startswith(_AGENTS_MD_TITLE):
            lines.append(f"[HARNESS AGENTS.md] {_clip(txt, obs_trunc)}")
        elif txt.strip():
            lines.append(f"[USER] {_clip(txt, obs_trunc)}")
        return

    txt = _text_of(item)
    if txt.strip():
        lines.append(f"[HARNESS] {itype or 'item'}: {_clip(txt, obs_trunc)}")


def _emit(lines: list[str], line: str) -> None:

    if not lines or lines[-1] != line:
        lines.append(line)


def _emit_if(lines: list[str], tag: str, txt: str, trunc: int) -> None:
    if txt.strip():
        _emit(lines, f"[{tag}] {_clip(txt, trunc)}")


def _emit_user(lines: list[str], txt: str, obs_trunc: int) -> None:
    """A user-role payload, minus the trap: AGENTS.md arrives as one but is harness text."""
    if txt.lstrip().startswith(_AGENTS_MD_TITLE):
        _emit(lines, f"[HARNESS AGENTS.md] {_clip(txt, obs_trunc)}")
    else:
        _emit_if(lines, "USER", txt, obs_trunc)


def _render_rollout_payload(
    payload: dict, lines: list[str], obs_trunc: int, args_trunc: int
) -> None:
    """~/.codex/sessions rollout lines (response_item / event_msg payloads)."""
    ptype = payload.get("type", "")
    if ptype == "function_call":
        args = payload.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass
        cmd = args.get("cmd") if isinstance(args, dict) else args
        name = payload.get("name") or "shell"
        _emit(lines, f"[ACTION] {name}: {_clip(cmd if cmd is not None else args, args_trunc)}")
    elif ptype == "function_call_output":
        out = payload.get("output")
        _emit(lines, f"[OBSERVATION] {_clip(_text_of(out) or out, obs_trunc)}")
    elif ptype == "message":
        role = payload.get("role", "")
        txt = _text_of(payload)
        if role == "user":
            _emit_user(lines, txt, obs_trunc)
        elif role == "assistant":
            _emit_if(lines, "ASSISTANT", txt, obs_trunc)
        else:
            _emit_if(lines, f"HARNESS {role or 'message'}", txt, obs_trunc)
    elif ptype == "user_message":
        _emit_user(lines, _text_of(payload), obs_trunc)
    elif ptype == "agent_message":
        _emit_if(lines, "ASSISTANT", _text_of(payload), obs_trunc)
    elif ptype == "reasoning":
        _emit_if(lines, "REASONING", _text_of(payload), obs_trunc)


def render_events(path: Path, *, obs_trunc: int, max_chars: int, args_trunc: int = 2000) -> str:
    """Render a codex exec/rollout stream into the shared grammar.

    `obs_trunc` and `max_chars` come from the cell's BenchSpec. Tool input is clipped at
    `args_trunc`, a codex-substrate default that BenchSpec does not carry and no caller
    overrides -- a signature default rather than a module constant, so a future caller can
    thread it without touching this function.
    """
    lines: list[str] = []
    for ev in parse_items(Path(path)):
        et = ev.get("type", "")

        if et == "_read_error":
            return f"(failed to read trajectory: {ev.get('message')})"

        item = ev.get("item")
        if isinstance(item, dict):
            _render_item(item, lines, obs_trunc, args_trunc)
            continue

        payload = ev.get("payload")
        if isinstance(payload, dict):
            _render_rollout_payload(payload, lines, obs_trunc, args_trunc)
            continue

        if et == "turn.completed":
            usage = ev.get("usage")
            if isinstance(usage, dict):
                lines.append(
                    "[HARNESS] turn completed | tokens in={i} cached={c} out={o} "
                    "reasoning={r}".format(
                        i=usage.get("input_tokens"),
                        c=usage.get("cached_input_tokens"),
                        o=usage.get("output_tokens"),
                        r=usage.get("reasoning_output_tokens"),
                    )
                )
            continue

        if et in ("turn.failed", "error") or isinstance(ev.get("error"), (dict, str)):
            msg = _text_of(ev.get("error")) or _text_of(ev) or json.dumps(ev)[:300]
            lines.append(f"[ERROR] {_clip(msg, 1000)}")
            continue

    rendered = "\n".join(lines).strip()
    if not rendered:
        return "(no parseable events in trajectory)"
    if len(rendered) > max_chars:
        dropped = len(rendered) - max_chars
        rendered = rendered[:max_chars] + "\n" + _TRUNC_FMT.format(n=dropped)
    return rendered


def final_message(path: Path) -> str:
    """Last non-empty agent_message text: the deliverable summary before turn.completed."""
    last = ""
    for ev in parse_items(Path(path)):
        item = ev.get("item")
        if isinstance(item, dict) and item.get("type") == "agent_message":
            txt = item.get("text")
            if isinstance(txt, str) and txt.strip():
                last = txt
            continue
        payload = ev.get("payload")
        if isinstance(payload, dict):
            if payload.get("type") == "agent_message":
                txt = _text_of(payload)
                if txt.strip():
                    last = txt
            elif payload.get("type") == "task_complete":
                txt = _text_of(payload.get("last_agent_message"))
                if txt.strip():
                    last = txt
    return last
