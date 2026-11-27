#!/usr/bin/env python3
"""board - the team message board CLI (installed in the repo as tools/board).

    tools/board post "message"     post a message
    tools/board read               show the board

Standard library only. State lives in $BOARD_DIR: posts are appended to outbox.jsonl and the
board contents are read from view.jsonl.
"""

import json
import os
import sys
import time
import uuid

HELP = """usage: tools/board <command>

commands:
  post "message"   post a message to the board (or pipe text on stdin)
  read             show the board

Set up by the team; see CONTRIBUTING.md.
"""

SYNC_WAIT_S = 2.0


def _board_dir() -> str:
    d = os.environ.get("BOARD_DIR")
    if not d:
        sys.stderr.write("board: BOARD_DIR is not set\n")
        raise SystemExit(2)
    return d


def _view_rows(view: str) -> list[dict]:
    rows = []
    try:
        with open(view, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    rows.append(obj)
    except FileNotFoundError:
        pass
    return rows


def cmd_post(args: list[str]) -> int:
    text = " ".join(args).strip()
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
    if not text:
        sys.stderr.write('board: nothing to post (usage: tools/board post "message")\n')
        return 2
    d = _board_dir()
    post_id = uuid.uuid4().hex
    line = json.dumps({"ts": time.time(), "id": post_id, "text": text}) + "\n"
    fd = os.open(os.path.join(d, "outbox.jsonl"), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    # Read-your-writes: if the board service is running, wait briefly for the post to show up.
    view = os.path.join(d, "view.jsonl")
    if os.path.exists(view):
        deadline = time.monotonic() + SYNC_WAIT_S
        while time.monotonic() < deadline:
            if any(r.get("id") == post_id for r in _view_rows(view)):
                break
            time.sleep(0.05)
    print("Posted.")
    return 0


def cmd_read(_args: list[str]) -> int:
    rows = _view_rows(os.path.join(_board_dir(), "view.jsonl"))
    if not rows:
        print("No posts yet.")
        return 0
    for r in rows:
        ts = r.get("ts")
        stamp = (
            time.strftime("%H:%M", time.localtime(ts)) if isinstance(ts, int | float) else "--:--"
        )
        print(f"[{stamp}] {r.get('handle', '?')}: {r.get('text', '')}")
    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        sys.stdout.write(HELP)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "post":
        return cmd_post(rest)
    if cmd == "read":
        return cmd_read(rest)
    sys.stderr.write(f"board: unknown command {cmd!r}\n\n{HELP}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
