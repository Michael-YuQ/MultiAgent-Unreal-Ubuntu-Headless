from __future__ import annotations

import pathlib
import sys
import unittest


SCRIPTS_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from web_backend.bootstrap.app_context import build_app_context
from web_backend.contexts.messaging.infrastructure.runtime_state import BackendRuntime
from web_backend.presentation.dashboard_page import build_dashboard_html


class DashboardRuntimeTest(unittest.TestCase):
    def test_dashboard_html_contains_bootstrap_payload(self):
        app_context = build_app_context()

        html = build_dashboard_html(
            port=8081,
            skill_lists=app_context.catalog.skill_lists,
            task_graphs=app_context.catalog.task_graphs,
            skill_allocations=app_context.catalog.skill_allocations,
        )

        self.assertIn('window.MA_DASHBOARD_BOOTSTRAP', html)
        self.assertIn('Ubuntu Headless UE Control Plane', html)
        app_context.shutdown()

    def test_web_review_action_advances_workflow(self):
        app_context = build_app_context()

        status, response = app_context.command_dispatch.queue_task_graph('fire_rescue')
        self.assertEqual(status, 200)

        task_message = app_context.runtime.dequeue_hitl_message()
        self.assertIsNotNone(task_message)

        status, response = app_context.review_workflow.handle_web_review_action(
            task_message['message_id'],
            approved=True,
        )

        self.assertEqual(status, 200)
        self.assertEqual(response['status'], 'approved')

        allocation_message = app_context.runtime.dequeue_hitl_message()
        self.assertIsNotNone(allocation_message)
        self.assertEqual(allocation_message['message_type'], 'skill_allocation')

        snapshot = app_context.runtime.build_dashboard_snapshot()
        self.assertEqual(snapshot['task_graph']['status'], 'approved')
        self.assertGreaterEqual(snapshot['summary']['pending_review_count'], 1)
        app_context.shutdown()

    def test_runtime_snapshot_includes_plan_status_from_feedback(self):
        runtime = BackendRuntime(
            configured_agents=[{'label': 'UAV-1', 'type': 'UAV', 'battery_level': 100, 'position': [0, 0, 0]}]
        )
        runtime.set_latest_skill_list(
            'single',
            'msg-1',
            {
                'name': 'Single',
                'description': 'Single test',
                'data': {
                    '0': {
                        'UAV-1': {'skill': 'take_off', 'params': {}},
                    }
                },
            },
        )
        runtime.record_platform_message({
            'message_type': 'skill_status_update',
            'payload': {
                'time_step': 0,
                'robot_id': 'UAV-1',
                'status': 'in_progress',
                'error_message': '',
            },
        })

        snapshot = runtime.build_dashboard_snapshot()
        self.assertEqual(snapshot['robots'][0]['runtime_status'], 'in_progress')
        self.assertEqual(snapshot['robots'][0]['plan'][0]['status'], 'in_progress')


if __name__ == '__main__':
    unittest.main()
