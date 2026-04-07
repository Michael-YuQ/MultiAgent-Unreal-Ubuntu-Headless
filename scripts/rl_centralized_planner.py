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


def main() -> None:
    parser = argparse.ArgumentParser(description='Run the centralized RL allocation baseline for a task graph')
    parser.add_argument('--task-key', required=True, help='Task graph key from the static catalog, e.g. fire_rescue')
    parser.add_argument('--algorithm', type=str, default='linear_q', choices=['linear_q', 'ppo'], help='Planning algorithm')
    parser.add_argument('--episodes', type=int, default=320, help='Training episodes for the linear-Q planner')
    parser.add_argument('--seed', type=int, default=7, help='Random seed')
    parser.add_argument('--json-out', type=str, default='', help='Optional path to save the generated allocation JSON')
    args = parser.parse_args()

    app_context = build_app_context()
    try:
        status, response = app_context.planner.plan_task_graph(
            task_key=args.task_key,
            algorithm=args.algorithm,
            episodes=args.episodes,
            seed=args.seed,
        )
        if status != 200:
            raise SystemExit(json.dumps(response, ensure_ascii=False, indent=2))

        print(json.dumps({
            'planner': response['planner'],
            'task_graph': response['task_graph'],
            'episodes': response['episodes'],
            'metrics': response['metrics'],
        }, ensure_ascii=False, indent=2))

        if args.json_out:
            output_path = pathlib.Path(args.json_out).resolve()
            output_path.write_text(
                json.dumps(response['allocation'], ensure_ascii=False, indent=2),
                encoding='utf-8',
            )
            print(f'\nSaved allocation to: {output_path}')
        else:
            print('\nAllocation Preview:')
            print(json.dumps(response['allocation'], ensure_ascii=False, indent=2))
    finally:
        app_context.shutdown()


if __name__ == '__main__':
    main()
