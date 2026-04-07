#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import pathlib
import sys


SCRIPTS_ROOT = pathlib.Path(__file__).resolve().parent
if str(SCRIPTS_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_ROOT))

from web_backend.bootstrap.app_context import build_app_context
from web_backend.contexts.catalog.infrastructure.static_catalog import TASK_GRAPHS


def main() -> None:
    parser = argparse.ArgumentParser(description='Benchmark centralized planners across all task graphs')
    parser.add_argument('--episodes', type=int, default=320, help='Training episodes per planner per task')
    parser.add_argument('--seed', type=int, default=7, help='Random seed')
    parser.add_argument(
        '--algorithms',
        nargs='+',
        default=['linear_q', 'ppo'],
        choices=['linear_q', 'ppo'],
        help='Planner algorithms to benchmark',
    )
    args = parser.parse_args()

    app_context = build_app_context()
    try:
        results: list[dict] = []
        for task_key in TASK_GRAPHS:
            for algorithm in args.algorithms:
                status, response = app_context.planner.plan_task_graph(
                    task_key,
                    algorithm=algorithm,
                    episodes=args.episodes,
                    seed=args.seed,
                )
                if status != 200:
                    results.append({
                        'task': task_key,
                        'algorithm': algorithm,
                        'error': response.get('error', 'unknown error'),
                    })
                    continue

                metrics = response['metrics']
                results.append({
                    'task': task_key,
                    'algorithm': algorithm,
                    'cost': metrics['rl_estimated_total_cost'],
                    'baseline_cost': metrics['baseline_estimated_total_cost'],
                    'improvement': metrics['estimated_improvement'],
                })

        print(json.dumps(results, ensure_ascii=False, indent=2))
    finally:
        app_context.shutdown()


if __name__ == '__main__':
    main()
