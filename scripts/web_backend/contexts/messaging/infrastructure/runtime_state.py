from __future__ import annotations

import json
import queue
import threading
import time
from copy import deepcopy
from datetime import datetime, timezone

from web_backend.contexts.review_workflow.domain.review_models import PendingReview


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def _normalize_status(status: str | None) -> str:
    if not status:
        return 'unknown'

    normalized = str(status).strip().lower().replace(' ', '_')
    aliases = {
        'inprogress': 'in_progress',
        'success': 'completed',
        'succeeded': 'completed',
        'complete': 'completed',
        'error': 'failed',
    }
    return aliases.get(normalized, normalized)


def _parse_time_step(value) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class BackendRuntime:
    def __init__(
        self,
        ue_connection_timeout_seconds: float = 5.0,
        configured_agents: list[dict] | None = None,
        ue_http_base: str | None = None,
    ):
        self.pending_platform_messages: list[dict] = []
        self.pending_hitl_messages: list[dict] = []
        self.platform_lock = threading.Lock()
        self.hitl_lock = threading.Lock()
        self.message_queue: queue.Queue[str] = queue.Queue()

        self.hitl_responses: list[dict] = []
        self.hitl_responses_lock = threading.Lock()

        self.pending_reviews: dict[str, PendingReview] = {}
        self.pending_reviews_lock = threading.Lock()

        self.ue_connection_timeout_seconds = ue_connection_timeout_seconds
        self.last_ue_poll_timestamp = 0.0
        self.ue_poll_lock = threading.Lock()

        self.dashboard_lock = threading.Lock()
        self.configured_agents = deepcopy(configured_agents or [])
        self.ue_http_base = (ue_http_base or 'http://127.0.0.1:8080').rstrip('/')
        self.latest_task_graph: dict | None = None
        self.latest_skill_allocation: dict | None = None
        self.latest_skill_list: dict | None = None
        self.latest_time_step_feedback: dict | None = None
        self.latest_skill_list_completed: dict | None = None
        self.latest_skill_status: dict[str, dict] = {}
        self.skill_status_timeline: dict[str, dict[int, dict]] = {}
        self.latest_world_state: dict = {'nodes': [], 'edges': []}
        self.latest_world_state_updated_at: str | None = None
        self.latest_world_state_error: str | None = None
        self.latest_world_state_error_at: str | None = None
        self.review_records: dict[str, dict] = {}
        self.recent_events: list[dict] = []

    def mark_ue_heartbeat(self) -> None:
        with self.ue_poll_lock:
            self.last_ue_poll_timestamp = time.time()

    def get_ue_connection_state(self) -> tuple[bool, float | None]:
        with self.ue_poll_lock:
            last_poll = self.last_ue_poll_timestamp

        if last_poll <= 0:
            return False, None

        age = time.time() - last_poll
        return age <= self.ue_connection_timeout_seconds, age

    def broadcast_message(self, msg_type: str, title: str, content, direction: str = 'incoming') -> None:
        payload = json.dumps({
            'type': msg_type,
            'title': title,
            'content': content,
            'direction': direction,
        }, ensure_ascii=False)
        self.message_queue.put(payload)

        with self.dashboard_lock:
            self.recent_events.insert(0, {
                'type': msg_type,
                'title': title,
                'direction': direction,
                'timestamp': _now_iso(),
            })
            del self.recent_events[50:]

        timestamp = datetime.now().strftime('%H:%M:%S')
        arrow = '>>>' if direction == 'outgoing' else '<<<'
        print(f'[{timestamp}] {arrow} {title}')

    def enqueue_platform_message(self, message: dict) -> None:
        with self.platform_lock:
            self.pending_platform_messages.append(message)

    def dequeue_platform_message(self) -> dict | None:
        with self.platform_lock:
            if not self.pending_platform_messages:
                return None
            return self.pending_platform_messages.pop(0)

    def enqueue_hitl_message(self, message: dict) -> None:
        with self.hitl_lock:
            self.pending_hitl_messages.append(message)

    def dequeue_hitl_message(self) -> dict | None:
        with self.hitl_lock:
            if not self.pending_hitl_messages:
                return None
            return self.pending_hitl_messages.pop(0)

    def hitl_queue_size(self) -> int:
        with self.hitl_lock:
            return len(self.pending_hitl_messages)

    def append_hitl_response(self, response: dict) -> None:
        with self.hitl_responses_lock:
            self.hitl_responses.append(response)

    def register_pending_review(
        self,
        message_id: str,
        review_type: str,
        catalog_key: str,
        payload: dict | None = None,
    ) -> None:
        with self.pending_reviews_lock:
            self.pending_reviews[message_id] = PendingReview(review_type=review_type, catalog_key=catalog_key)

        with self.dashboard_lock:
            self.review_records[message_id] = {
                'message_id': message_id,
                'review_type': review_type,
                'catalog_key': catalog_key,
                'payload': deepcopy(payload) if payload is not None else None,
                'status': 'pending',
                'approved': None,
                'submitted_at': _now_iso(),
                'decided_at': None,
                'decision_source': None,
                'rejection_reason': '',
            }

    def pop_pending_review(self, message_id: str) -> PendingReview | None:
        with self.pending_reviews_lock:
            return self.pending_reviews.pop(message_id, None)

    def set_latest_task_graph(self, task_key: str, message_id: str, data: dict, status: str = 'pending_review') -> None:
        with self.dashboard_lock:
            self.latest_task_graph = {
                'task_key': task_key,
                'message_id': message_id,
                'status': status,
                'updated_at': _now_iso(),
                'data': deepcopy(data),
            }

    def set_latest_skill_allocation(
        self,
        allocation_key: str,
        message_id: str,
        data: dict,
        status: str = 'pending_review',
    ) -> None:
        with self.dashboard_lock:
            self.latest_skill_allocation = {
                'allocation_key': allocation_key,
                'message_id': message_id,
                'status': status,
                'updated_at': _now_iso(),
                'data': deepcopy(data),
            }

    def set_latest_skill_list(self, skill_key: str, message_id: str, data: dict, status: str = 'queued') -> None:
        with self.dashboard_lock:
            self.latest_skill_list = {
                'skill_key': skill_key,
                'message_id': message_id,
                'status': status,
                'updated_at': _now_iso(),
                'data': deepcopy(data),
            }

    def mark_review_decision(
        self,
        message_id: str,
        approved: bool,
        source: str,
        rejection_reason: str = '',
    ) -> None:
        with self.dashboard_lock:
            record = self.review_records.get(message_id)
            if record is None:
                return

            record['approved'] = approved
            record['status'] = 'approved' if approved else 'rejected'
            record['decided_at'] = _now_iso()
            record['decision_source'] = source
            record['rejection_reason'] = rejection_reason

            if self.latest_task_graph and self.latest_task_graph.get('message_id') == message_id:
                self.latest_task_graph['status'] = record['status']
                self.latest_task_graph['updated_at'] = record['decided_at']

            if self.latest_skill_allocation and self.latest_skill_allocation.get('message_id') == message_id:
                self.latest_skill_allocation['status'] = record['status']
                self.latest_skill_allocation['updated_at'] = record['decided_at']

    def record_platform_message(self, message: dict) -> None:
        payload = message.get('payload') or {}
        message_type = str(message.get('message_type', '')).strip().lower()

        with self.dashboard_lock:
            if message_type == 'skill_status_update':
                robot_id = str(payload.get('robot_id') or '').strip()
                if not robot_id:
                    return

                status_record = {
                    'robot_id': robot_id,
                    'time_step': _parse_time_step(payload.get('time_step')),
                    'status': _normalize_status(payload.get('status')),
                    'error_message': payload.get('error_message', ''),
                    'message': payload.get('error_message', ''),
                    'updated_at': _now_iso(),
                }
                self.latest_skill_status[robot_id] = status_record
                time_step = status_record.get('time_step')
                if time_step is not None:
                    self.skill_status_timeline.setdefault(robot_id, {})[time_step] = deepcopy(status_record)
                return

            if message_type != 'task_feedback':
                return

            if payload.get('feedback_type') == 'timestep' or (
                'time_step' in payload and isinstance(payload.get('feedbacks'), list)
            ):
                self.latest_time_step_feedback = deepcopy(payload)
                for feedback in payload.get('feedbacks', []):
                    metadata = feedback.get('data') or {}
                    robot_id = (
                        metadata.get('robot_label')
                        or feedback.get('agent_id')
                        or metadata.get('robot_id')
                    )
                    if not robot_id:
                        continue

                    status_record = {
                        'robot_id': str(robot_id),
                        'time_step': _parse_time_step(payload.get('time_step')),
                        'status': 'completed' if feedback.get('success') else 'failed',
                        'skill': feedback.get('skill'),
                        'message': feedback.get('message', ''),
                        'error_message': '' if feedback.get('success') else feedback.get('message', ''),
                        'updated_at': _now_iso(),
                    }
                    self.latest_skill_status[str(robot_id)] = status_record
                    time_step = status_record.get('time_step')
                    if time_step is not None:
                        self.skill_status_timeline.setdefault(str(robot_id), {})[time_step] = deepcopy(status_record)
                return

            if 'all_feedbacks' in payload or 'completed_time_steps' in payload:
                self.latest_skill_list_completed = deepcopy(payload)
                for feedback_group in payload.get('all_feedbacks', []):
                    time_step = _parse_time_step(feedback_group.get('time_step'))
                    if time_step is None:
                        continue
                    for feedback in feedback_group.get('feedbacks', []):
                        metadata = feedback.get('data') or {}
                        robot_id = (
                            metadata.get('robot_label')
                            or feedback.get('agent_id')
                            or metadata.get('robot_id')
                        )
                        if not robot_id:
                            continue

                        status_record = {
                            'robot_id': str(robot_id),
                            'time_step': time_step,
                            'status': 'completed' if feedback.get('success') else 'failed',
                            'skill': feedback.get('skill'),
                            'message': feedback.get('message', ''),
                            'error_message': '' if feedback.get('success') else feedback.get('message', ''),
                            'updated_at': _now_iso(),
                        }
                        self.latest_skill_status[str(robot_id)] = status_record
                        self.skill_status_timeline.setdefault(str(robot_id), {})[time_step] = deepcopy(status_record)

    def update_world_state(self, snapshot: dict) -> None:
        with self.dashboard_lock:
            self.latest_world_state = deepcopy(snapshot)
            self.latest_world_state_updated_at = _now_iso()
            self.latest_world_state_error = None
            self.latest_world_state_error_at = None

    def record_world_state_error(self, error_message: str) -> None:
        with self.dashboard_lock:
            self.latest_world_state_error = error_message
            self.latest_world_state_error_at = _now_iso()

    def build_dashboard_snapshot(self) -> dict:
        connected, age = self.get_ue_connection_state()

        with self.dashboard_lock:
            configured_agents = deepcopy(self.configured_agents)
            latest_world_state = deepcopy(self.latest_world_state)
            latest_task_graph = deepcopy(self.latest_task_graph)
            latest_skill_allocation = deepcopy(self.latest_skill_allocation)
            latest_skill_list = deepcopy(self.latest_skill_list)
            latest_time_step_feedback = deepcopy(self.latest_time_step_feedback)
            latest_skill_list_completed = deepcopy(self.latest_skill_list_completed)
            latest_skill_status = deepcopy(self.latest_skill_status)
            skill_status_timeline = deepcopy(self.skill_status_timeline)
            review_records = deepcopy(self.review_records)
            recent_events = deepcopy(self.recent_events)
            latest_world_state_updated_at = self.latest_world_state_updated_at
            latest_world_state_error = self.latest_world_state_error
            latest_world_state_error_at = self.latest_world_state_error_at

        world_nodes_by_label: dict[str, dict] = {}
        for node in latest_world_state.get('nodes', []):
            properties = node.get('properties') or {}
            label = str(properties.get('label') or node.get('id') or '').strip()
            if not label:
                continue
            world_nodes_by_label[label] = node

        plan_source = latest_skill_allocation or latest_skill_list
        plan_data = {}
        if plan_source:
            plan_data = (plan_source.get('data') or {}).get('data') or plan_source.get('data') or {}

        plan_by_robot: dict[str, list[dict]] = {}
        for raw_time_step, assignments in plan_data.items():
            time_step = _parse_time_step(raw_time_step)
            if time_step is None or not isinstance(assignments, dict):
                continue

            for robot_id, assignment in assignments.items():
                if not isinstance(assignment, dict):
                    continue

                plan_by_robot.setdefault(str(robot_id), []).append({
                    'time_step': time_step,
                    'skill': assignment.get('skill', ''),
                    'params': deepcopy(assignment.get('params', {})),
                    'status': 'pending',
                    'message': '',
                })

        for robot_id, items in plan_by_robot.items():
            items.sort(key=lambda item: item['time_step'])
            for item in items:
                status_info = skill_status_timeline.get(robot_id, {}).get(item['time_step'])
                if not status_info:
                    continue
                item['status'] = _normalize_status(status_info.get('status'))
                item['message'] = status_info.get('message', '')

        configured_by_label = {
            str(agent.get('label')): agent
            for agent in configured_agents
            if agent.get('label')
        }

        known_labels = {
            *configured_by_label.keys(),
            *world_nodes_by_label.keys(),
            *plan_by_robot.keys(),
            *latest_skill_status.keys(),
        }

        robots: list[dict] = []
        plan_status_counts = {
            'pending': 0,
            'in_progress': 0,
            'completed': 0,
            'failed': 0,
            'unknown': 0,
        }

        for label in sorted(known_labels):
            world_node = world_nodes_by_label.get(label, {})
            properties = world_node.get('properties') or {}
            shape = world_node.get('shape') or {}
            configured = configured_by_label.get(label, {})
            plan_items = deepcopy(plan_by_robot.get(label, []))
            status_info = latest_skill_status.get(label)

            for item in plan_items:
                normalized = _normalize_status(item.get('status'))
                plan_status_counts[normalized if normalized in plan_status_counts else 'unknown'] += 1

            position = None
            center = shape.get('center')
            if isinstance(center, list) and len(center) >= 3:
                position = {'x': center[0], 'y': center[1], 'z': center[2]}
            elif isinstance(configured.get('position'), list) and len(configured['position']) >= 3:
                position = {
                    'x': configured['position'][0],
                    'y': configured['position'][1],
                    'z': configured['position'][2],
                }

            current_plan_item = None
            time_step = status_info.get('time_step') if status_info else None
            if time_step is not None:
                current_plan_item = next(
                    (item for item in plan_items if item['time_step'] == time_step),
                    None,
                )

            if current_plan_item is None:
                current_plan_item = next(
                    (
                        item for item in plan_items
                        if _normalize_status(item.get('status')) in {'in_progress', 'pending'}
                    ),
                    None,
                )

            next_skills = [
                item['skill']
                for item in plan_items
                if _normalize_status(item.get('status')) == 'pending'
            ][:3]

            runtime_status = _normalize_status(
                (status_info or {}).get('status') or properties.get('status')
            )
            if runtime_status == 'unknown' and plan_items:
                runtime_status = 'pending'

            robots.append({
                'label': label,
                'id': str(world_node.get('id') or configured.get('id') or label),
                'type': properties.get('type') or configured.get('type') or 'Unknown',
                'battery_level': properties.get('battery_level', configured.get('battery_level')),
                'scene_status': properties.get('status', configured.get('status', 'unknown')),
                'runtime_status': runtime_status,
                'location_label': properties.get('location_label', ''),
                'position': position,
                'current_time_step': current_plan_item['time_step'] if current_plan_item else None,
                'current_skill': current_plan_item['skill'] if current_plan_item else '',
                'status_message': (status_info or {}).get('message', ''),
                'plan': plan_items,
                'next_skills': next_skills,
            })

        review_list = sorted(
            (
                {
                    'message_id': record['message_id'],
                    'review_type': record['review_type'],
                    'catalog_key': record['catalog_key'],
                    'status': record['status'],
                    'approved': record['approved'],
                    'submitted_at': record['submitted_at'],
                    'decided_at': record['decided_at'],
                    'decision_source': record['decision_source'],
                    'rejection_reason': record['rejection_reason'],
                }
                for record in review_records.values()
            ),
            key=lambda item: item['submitted_at'],
            reverse=True,
        )

        robot_status_counts: dict[str, int] = {}
        for robot in robots:
            robot_status = robot['runtime_status']
            robot_status_counts[robot_status] = robot_status_counts.get(robot_status, 0) + 1

        return {
            'server_time': _now_iso(),
            'ue_connection': {
                'connected': connected,
                'last_poll_seconds_ago': round(age, 3) if age is not None else None,
                'timeout_seconds': self.ue_connection_timeout_seconds,
                'ue_http_base': self.ue_http_base,
                'world_state_updated_at': latest_world_state_updated_at,
                'world_state_error': latest_world_state_error,
                'world_state_error_at': latest_world_state_error_at,
            },
            'task_graph': latest_task_graph,
            'skill_allocation': latest_skill_allocation,
            'skill_list': latest_skill_list,
            'latest_time_step_feedback': latest_time_step_feedback,
            'latest_skill_list_completed': latest_skill_list_completed,
            'reviews': review_list[:20],
            'robots': robots,
            'summary': {
                'configured_robot_count': len(configured_agents),
                'observed_robot_count': len(robots),
                'robot_status_counts': robot_status_counts,
                'plan_status_counts': plan_status_counts,
                'pending_review_count': sum(1 for record in review_list if record['status'] == 'pending'),
            },
            'recent_events': recent_events[:12],
        }
