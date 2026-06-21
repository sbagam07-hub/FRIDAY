from __future__ import annotations

from friday_runtime import build_friday_agent


def main() -> None:
    agent = build_friday_agent(dry_run=True)

    examples = (
        "open text editor",
        "open example.com",
        "look up current weather",
        "debug this python script",
        "explain why the sky is blue",
    )

    for example in examples:
        response = agent.handle(example)
        print("=" * 60)
        print(f"Input: {example}")
        print(f"Route: {response.decision.route.value}")
        print(f"Reason: {response.decision.reason}")
        print(f"Response: {response.message}")


if __name__ == "__main__":
    main()
