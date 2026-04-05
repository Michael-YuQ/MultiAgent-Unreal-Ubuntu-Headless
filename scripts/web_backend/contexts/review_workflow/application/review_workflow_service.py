from __future__ import annotations

from web_backend.contexts.catalog.infrastructure.static_catalog import StaticCatalog
from web_backend.contexts.messaging.application.message_factory import MessageFactory
from web_backend.contexts.messaging.infrastructure.runtime_state import BackendRuntime


class ReviewWorkflowService:
    def __init__(self, catalog: StaticCatalog, runtime: BackendRuntime, message_factory: MessageFactory):
        self.catalog = catalog
        self.runtime = runtime
        self.message_factory = message_factory

    def register_task_graph_review(self, message_id: str, task_key: str, payload: dict | None = None) -> None:
        self.runtime.register_pending_review(message_id, 'task_graph', task_key, payload)

    def register_skill_allocation_review(
        self,
        message_id: str,
        allocation_key: str,
        payload: dict | None = None,
    ) -> None:
        self.runtime.register_pending_review(message_id, 'skill_allocation', allocation_key, payload)

    def handle_review_response(self, response: dict) -> None:
        payload = response.get('payload', {})
        original_message_id = payload.get('original_message_id')
        approved = payload.get('approved')
        rejection_reason = payload.get('rejection_reason', '')

        if not original_message_id:
            return

        pending_review = self.runtime.pop_pending_review(original_message_id)
        if pending_review is None:
            return

        self.runtime.mark_review_decision(
            original_message_id,
            approved=approved is True,
            source='ue',
            rejection_reason=rejection_reason,
        )

        if approved is not True:
            return

        if pending_review.review_type == 'task_graph':
            self._queue_skill_allocation(pending_review.catalog_key)
            return

        if pending_review.review_type == 'skill_allocation':
            self._queue_skill_list(pending_review.catalog_key)

    def handle_web_review_action(
        self,
        message_id: str,
        approved: bool,
        rejection_reason: str = '',
    ) -> tuple[int, dict]:
        pending_review = self.runtime.pop_pending_review(message_id)
        if pending_review is None:
            return 404, {'error': f'Unknown or already handled review: {message_id}'}

        self.runtime.mark_review_decision(
            message_id,
            approved=approved,
            source='web',
            rejection_reason=rejection_reason,
        )

        action = 'approved' if approved else 'rejected'
        self.runtime.broadcast_message(
            'review_response',
            f'Web Review: {pending_review.review_type} {action}',
            {
                'message_id': message_id,
                'review_type': pending_review.review_type,
                'catalog_key': pending_review.catalog_key,
                'approved': approved,
                'rejection_reason': rejection_reason,
            },
            'incoming',
        )

        if not approved:
            return 200, {
                'status': 'rejected',
                'message_id': message_id,
                'review_type': pending_review.review_type,
                'catalog_key': pending_review.catalog_key,
            }

        if pending_review.review_type == 'task_graph':
            self._queue_skill_allocation(pending_review.catalog_key)
        elif pending_review.review_type == 'skill_allocation':
            self._queue_skill_list(pending_review.catalog_key)

        return 200, {
            'status': 'approved',
            'message_id': message_id,
            'review_type': pending_review.review_type,
            'catalog_key': pending_review.catalog_key,
        }

    def _queue_skill_allocation(self, task_key: str) -> None:
        allocation = self.catalog.get_skill_allocation(task_key)
        if allocation is None:
            return

        auto_message = self.message_factory.create_skill_allocation_message(allocation, category='review')
        self.runtime.enqueue_hitl_message(auto_message)
        self.runtime.set_latest_skill_allocation(task_key, auto_message['message_id'], allocation)
        self.register_skill_allocation_review(auto_message['message_id'], task_key, allocation)
        self.runtime.broadcast_message('sent', f'Auto Skill Allocation: {task_key}', auto_message, 'outgoing')
        print(f"[HITL Auto-Trigger] Automatically queued Skill Allocation for approved Task Graph '{task_key}'")

    def _queue_skill_list(self, allocation_key: str) -> None:
        skill_list_entry = self.catalog.get_skill_list(allocation_key)
        if skill_list_entry is None:
            return

        auto_message = self.message_factory.create_skill_list_message(skill_list_entry['data'])
        self.runtime.enqueue_platform_message(auto_message)
        self.runtime.set_latest_skill_list(allocation_key, auto_message['message_id'], skill_list_entry)
        self.runtime.broadcast_message('sent', f'Auto Execute Skill List: {allocation_key}', auto_message, 'outgoing')
        print(f"[HITL Auto-Trigger] Automatically queued Skill List execution for approved Skill Allocation '{allocation_key}'")
