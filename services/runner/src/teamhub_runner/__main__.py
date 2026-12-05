"""Run the Team Hub runner on your machine.

    uv run teamhub-runner --owner priya.n --repo agenthub-v2=.

It connects OUT to the hub over a WebSocket and waits. When you ask for a skill on the canvas
(or with `make runner-ask`), the request arrives here, the runner checks it, asks you y/n, runs the
pinned skill version and sends the result back. Ctrl+C stops it.
"""

import argparse
import asyncio
import json
import os
from pathlib import Path

import websockets
from teamhub_shared.models import RunnerMessage, RunRequest
from teamhub_shared.runner import DEFAULT_DIR, SkillBundle, SkillRegistry, short

from teamhub_runner.core import Runner


def ask_in_terminal(req: RunRequest, bundle: SkillBundle) -> bool:
    print()
    print("┌─ Team Hub wants to run a skill on this machine")
    print(f"│  skill    {short(req.skill)}  ({bundle.manifest.mode} only)")
    print(f"│  what     {bundle.manifest.description}")
    print(f"│  inputs   {', '.join(f'{k}={v}' for k, v in req.inputs.items())}")
    print(f"│  asked by {req.requested_by}, expires {req.expires_at:%H:%M:%S} UTC")
    answer = input("└─ Run it? [y/N] ")
    return answer.strip().lower() in {"y", "yes"}


async def serve(runner: Runner, url: str, token: str | None) -> None:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    delay = 1
    while True:
        try:
            async with websockets.connect(url, additional_headers=headers) as ws:
                hello = runner.hello()
                await ws.send(
                    RunnerMessage(
                        type="hello", payload=hello.model_dump(mode="json")
                    ).model_dump_json()
                )
                reply = json.loads(await ws.recv())
                if reply.get("type") != "hello":
                    raise RuntimeError(reply.get("payload", {}).get("message", "hub refused hello"))
                delay = 1
                print(f"Connected to {url} as {runner.name} for {runner.owner}.")
                print(
                    "Skill versions on this machine: " + ", ".join(short(s) for s in hello.skills)
                )
                print("Waiting for requests. Ask from the hub, or run `make runner-ask`.")
                async for raw in ws:
                    msg = RunnerMessage.model_validate_json(raw)
                    if msg.type != "request":
                        continue
                    req = RunRequest.model_validate(msg.payload)
                    print(f"\nRequest {req.id}: {req.skill.ref} from {req.requested_by}")
                    replies = await asyncio.to_thread(runner.handle, req)
                    for r in replies:
                        kind = "ack" if r.__class__.__name__ == "RunAck" else "result"
                        await ws.send(
                            RunnerMessage(
                                type=kind, payload=r.model_dump(mode="json")
                            ).model_dump_json()
                        )
        except (OSError, websockets.ConnectionClosed, RuntimeError) as exc:
            print(f"Not connected ({exc}); retrying in {delay}s")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30)


def main() -> None:
    parser = argparse.ArgumentParser(description="Team Hub runner (local example)")
    parser.add_argument("--hub", default=os.environ.get("TEAMHUB_URL", "http://localhost:8000"))
    parser.add_argument("--owner", default=os.environ.get("TEAMHUB_USER", "priya.n"))
    parser.add_argument("--name", default=os.environ.get("TEAMHUB_RUNNER_NAME", "my-laptop"))
    parser.add_argument("--repo", action="append", default=[], help="alias=path, repeatable")
    parser.add_argument("--skills-dir", default=str(DEFAULT_DIR))
    parser.add_argument("--yes", action="append", default=[], help="pre-allow a read-only skill")
    args = parser.parse_args()

    repos = dict(r.split("=", 1) for r in args.repo) or {"agenthub-v2": "."}
    runner = Runner(
        name=args.name,
        owner=args.owner,
        repos={alias: Path(path).resolve() for alias, path in repos.items()},
        registry=SkillRegistry.load(Path(args.skills_dir)),
        ask=ask_in_terminal,
        auto_yes=set(args.yes),
    )
    url = (
        args.hub.replace("http://", "ws://").replace("https://", "wss://").rstrip("/")
        + "/v1/runner/ws"
    )
    try:
        asyncio.run(serve(runner, url, os.environ.get("TEAMHUB_RUNNER_TOKEN")))
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
