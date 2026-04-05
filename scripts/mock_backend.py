#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Mock Backend Server with Web UI.

Bootstrap entrypoint for the Python web backend.
"""

import argparse
import sys

from web_backend.bootstrap.app_context import build_app_context
from web_backend.presentation.http_handler import MockBackendHandler


def main() -> None:
    parser = argparse.ArgumentParser(description='MultiAgent-Unreal Mock Backend Server with Web UI')
    parser.add_argument('--port', type=int, default=8081, help='Server port (default: 8081, matches UE5 planner_url)')
    parser.add_argument('--host', type=str, default='0.0.0.0', help='Server address (default: 0.0.0.0)')
    parser.add_argument(
        '--ue-http-base',
        type=str,
        default='http://127.0.0.1:8080',
        help='UE local HTTP server base URL for /api/world_state polling (default: http://127.0.0.1:8080)',
    )
    parser.add_argument(
        '--world-state-poll-interval',
        type=float,
        default=1.0,
        help='Polling interval for UE /api/world_state in seconds (default: 1.0)',
    )
    args = parser.parse_args()

    server_address = (args.host, args.port)

    from http.server import ThreadingHTTPServer

    httpd = ThreadingHTTPServer(server_address, MockBackendHandler)
    httpd.app_context = build_app_context(  # type: ignore[attr-defined]
        ue_http_base=args.ue_http_base,
        world_state_poll_interval=args.world_state_poll_interval,
    )

    print('=' * 60)
    print('  MultiAgent-Unreal Headless Dashboard Server')
    print('=' * 60)
    print(f'  🌐 Dashboard:    http://localhost:{args.port}')
    print(f'  🎮 Console:      http://localhost:{args.port}/console')
    print(f'  📡 Platform API: http://{args.host}:{args.port}/api/sim/poll')
    print(f'  🔄 HITL API:     http://{args.host}:{args.port}/api/hitl/poll')
    print(f'  🛰 UE World API: {args.ue_http_base}/api/world_state?category=robot')
    print('=' * 60)
    print('  Waiting for connections...')
    print('  Press Ctrl+C to stop')
    print('=' * 60)
    print()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print('\nServer stopped')
        httpd.app_context.shutdown()  # type: ignore[attr-defined]
        httpd.shutdown()
        sys.exit(0)


if __name__ == '__main__':
    main()
