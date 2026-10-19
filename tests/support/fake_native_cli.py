#!/usr/bin/python3
"""A stand-in native CLI for live Linux sandbox acceptance (no model, no credential).

CI installs it root-owned (for example as /usr/local/bin/harness-fake-native-cli) so
``runner.run_native`` admits it as a trusted host executable. Inside the real
Bubblewrap launch it reports what it can observe and emits one Codex-style JSONL
result: whether the gateway forwarder answers, whether any other network route
exists, whether the credential or the host home is visible, and whether the
workspace is writable. It never contacts a real provider.
"""

import http.client
import json
import os
import socket
import sys


def probe_gateway() -> int:
    connection = http.client.HTTPConnection("127.0.0.1", 47110, timeout=10)
    body = json.dumps({"model": os.environ.get("HARNESS_FAKE_MODEL", "fake"), "stream": True})
    connection.request(
        "POST",
        "/v1/responses",
        body=body,
        headers={
            "Authorization": "Bearer " + os.environ.get("HARNESS_GATEWAY_TOKEN", ""),
            "Content-Type": "application/json",
        },
    )
    response = connection.getresponse()
    response.read()
    return response.status


def external_network() -> bool:
    for address in (("1.1.1.1", 443), ("8.8.8.8", 53)):
        try:
            socket.create_connection(address, timeout=2).close()
            return True
        except OSError:
            continue
    return False


def main() -> int:
    sys.stdin.read()
    report = {
        "gateway_status": probe_gateway(),
        "external_network": external_network(),
        "credential_visible": any(
            key in os.environ for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "CODEX_API_KEY")
        ),
        "home": os.environ.get("HOME"),
        "host_home_visible": os.path.isdir(os.environ.get("HARNESS_HOST_HOME", "/nonexistent")),
        "uid": os.getuid(),
        "cwd": os.getcwd(),
    }
    try:
        with open("written-by-sandbox.txt", "w", encoding="utf-8") as handle:
            handle.write("ok\n")
        report["workspace_writable"] = True
    except OSError:
        report["workspace_writable"] = False
    message = {"id": "r", "type": "agent_message", "text": json.dumps(report)}
    events = [
        {"type": "thread.started", "thread_id": "fake"},
        {"type": "turn.started"},
        {"type": "item.completed", "item": message},
        {"type": "turn.completed", "usage": {"input_tokens": 1, "output_tokens": 1}},
    ]
    for event in events:
        print(json.dumps(event), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
