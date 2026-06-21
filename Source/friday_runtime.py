from __future__ import annotations

from friday_agent import FridayAgent
from friday_handlers import build_default_handlers


def build_friday_agent(
    dry_run: bool = True,
    local_dry_run: bool | None = None,
    web_dry_run: bool | None = None,
    web_browser: str | None = None,
) -> FridayAgent:
    model, web, local, memory = build_default_handlers(
        dry_run=web_dry_run if web_dry_run is not None else dry_run,
        local_dry_run=local_dry_run if local_dry_run is not None else dry_run,
        web_browser=web_browser,
    )
    return FridayAgent(model=model, web=web, local=local, memory=memory)


def handle_command(command: str, dry_run: bool = True) -> str:
    agent = build_friday_agent(dry_run=dry_run)
    response = agent.handle(command)
    return (
        f"Route: {response.decision.route.value}\n"
        f"Reason: {response.decision.reason}\n"
        f"Response: {response.message}"
    )
