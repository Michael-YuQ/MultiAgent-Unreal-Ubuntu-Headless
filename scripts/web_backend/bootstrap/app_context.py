from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from web_backend.contexts.catalog.infrastructure.static_catalog import StaticCatalog, build_static_catalog
from web_backend.contexts.console.application.command_dispatch_service import CommandDispatchService
from web_backend.contexts.demo.application.demo_action_service import DemoActionService
from web_backend.contexts.messaging.application.message_factory import MessageFactory
from web_backend.contexts.messaging.infrastructure.runtime_state import BackendRuntime
from web_backend.contexts.messaging.infrastructure.ue_world_state_poller import UEWorldStatePoller
from web_backend.contexts.planner.application.centralized_rl_planner_service import CentralizedRLPlannerService
from web_backend.contexts.review_workflow.application.review_workflow_service import ReviewWorkflowService


@dataclass(slots=True)
class MockBackendAppContext:
    catalog: StaticCatalog
    runtime: BackendRuntime
    message_factory: MessageFactory
    review_workflow: ReviewWorkflowService
    command_dispatch: CommandDispatchService
    demo_action: DemoActionService
    planner: CentralizedRLPlannerService
    world_state_poller: UEWorldStatePoller

    def shutdown(self) -> None:
        self.world_state_poller.stop()


def _load_configured_agents(repo_root: Path) -> list[dict]:
    simulation_config_path = repo_root / 'config' / 'simulation.json'
    if not simulation_config_path.is_file():
        return []

    try:
        simulation_config = json.loads(simulation_config_path.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return []

    map_type = (
        simulation_config.get('simulation', {}).get('map_type')
        or 'Downtown'
    )
    map_config_path = repo_root / 'config' / 'maps' / f'{map_type}.json'
    if not map_config_path.is_file():
        return []

    try:
        map_config = json.loads(map_config_path.read_text(encoding='utf-8'))
    except json.JSONDecodeError:
        return []

    agents: list[dict] = []
    for group in map_config.get('agents', []):
        agent_type = group.get('type', 'Unknown')
        for instance in group.get('instances', []):
            label = instance.get('label')
            if not label:
                continue
            agents.append({
                'id': label,
                'label': label,
                'type': agent_type,
                'battery_level': instance.get('battery_level'),
                'position': instance.get('position'),
                'rotation': instance.get('rotation'),
                'status': 'idle',
            })
    return agents


def build_app_context(
    *,
    ue_http_base: str = 'http://127.0.0.1:8080',
    world_state_poll_interval: float = 1.0,
) -> MockBackendAppContext:
    repo_root = Path(__file__).resolve().parents[3]
    catalog = build_static_catalog()
    runtime = BackendRuntime(
        configured_agents=_load_configured_agents(repo_root),
        ue_http_base=ue_http_base,
    )
    message_factory = MessageFactory()
    review_workflow = ReviewWorkflowService(
        catalog=catalog,
        runtime=runtime,
        message_factory=message_factory,
    )
    command_dispatch = CommandDispatchService(
        catalog=catalog,
        runtime=runtime,
        message_factory=message_factory,
        review_workflow=review_workflow,
    )
    demo_action = DemoActionService(command_dispatch=command_dispatch)
    planner = CentralizedRLPlannerService(catalog=catalog, runtime=runtime)
    world_state_poller = UEWorldStatePoller(
        runtime=runtime,
        ue_http_base=ue_http_base,
        poll_interval_seconds=world_state_poll_interval,
    )
    world_state_poller.start()

    return MockBackendAppContext(
        catalog=catalog,
        runtime=runtime,
        message_factory=message_factory,
        review_workflow=review_workflow,
        command_dispatch=command_dispatch,
        demo_action=demo_action,
        planner=planner,
        world_state_poller=world_state_poller,
    )
