from __future__ import annotations

import pathlib
import sys
import unittest


SCRIPTS_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from web_backend.bootstrap.app_context import build_app_context


class CentralizedRLPlannerTest(unittest.TestCase):
    def test_planner_generates_allocation_for_fire_rescue(self):
        app_context = build_app_context()
        try:
            status, response = app_context.planner.plan_task_graph(
                'fire_rescue',
                episodes=80,
                seed=3,
            )
        finally:
            app_context.shutdown()

        self.assertEqual(status, 200, msg=response)
        self.assertEqual(response['status'], 'planned')
        self.assertEqual(response['planner'], 'centralized_rl_linear_q')
        self.assertIn('allocation', response)
        self.assertIn('metrics', response)
        self.assertTrue(response['allocation']['data'])
        self.assertIn('rl_estimated_total_cost', response['metrics'])
        self.assertIn('baseline_estimated_total_cost', response['metrics'])

    def test_planner_updates_runtime_snapshot(self):
        app_context = build_app_context()
        try:
            status, response = app_context.planner.plan_task_graph(
                'cargo_delivery',
                episodes=60,
                seed=5,
            )
            snapshot = app_context.runtime.build_dashboard_snapshot()
        finally:
            app_context.shutdown()

        self.assertEqual(status, 200, msg=response)
        self.assertEqual(snapshot['skill_allocation']['status'], 'rl_generated')
        self.assertIn('planner_metrics', snapshot['skill_allocation']['data'])

    def test_ppo_planner_generates_allocation(self):
        app_context = build_app_context()
        try:
            status, response = app_context.planner.plan_task_graph(
                'warehouse_patrol',
                algorithm='ppo',
                episodes=80,
                seed=11,
            )
        finally:
            app_context.shutdown()

        self.assertEqual(status, 200, msg=response)
        self.assertEqual(response['planner'], 'centralized_rl_linear_ppo')
        self.assertTrue(response['allocation']['data'])
        self.assertEqual(response['metrics']['algorithm'], 'centralized_rl_linear_ppo')


if __name__ == '__main__':
    unittest.main()
