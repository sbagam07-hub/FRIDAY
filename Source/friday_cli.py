from __future__ import annotations

import argparse

from friday_runtime import build_friday_agent


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the FRIDAY agent router.")
    parser.add_argument(
        "--live-local",
        action="store_true",
        help="Allow local commands like 'open <app>' to launch apps.",
    )
    args = parser.parse_args()

    agent = build_friday_agent(dry_run=not args.live_local)

    print("FRIDAY agent router is running. Type 'exit' to quit.")
    if args.live_local:
        print("Local actions: live")
    else:
        print("Local actions: dry-run. Restart with --live-local to launch apps.")

    while True:
        user_input = input("You: ").strip()
        if user_input.lower() in {"exit", "quit"}:
            print("FRIDAY: Goodbye.")
            return

        response = agent.handle(user_input)
        print(f"Route: {response.decision.route.value}")
        print(f"Reason: {response.decision.reason}")
        if response.decision.canonical_text and response.decision.canonical_text != user_input:
            print(f"Understood as: {response.decision.canonical_text}")
        print(f"FRIDAY: {response.message}")


if __name__ == "__main__":
    main()
