from __future__ import annotations

import json
import math
import random
import uuid
from dataclasses import dataclass
from itertools import combinations

import numpy as np

from web_backend.contexts.catalog.infrastructure.static_catalog import StaticCatalog
from web_backend.contexts.messaging.infrastructure.runtime_state import BackendRuntime
from web_backend.contexts.planner.domain.rl_planner_models import (
    PlannerAction,
    PlannerRobot,
    PlannerState,
    PlannerStepTrace,
    PlannerTask,
)


SKILL_DURATION_BY_COMMAND = {
    'take_off': 1.0,
    'land': 1.0,
    'navigate': 2.2,
    'search': 3.0,
    'broadcast': 1.6,
    'place': 2.4,
    'guide': 2.6,
    'handle_hazard': 3.2,
    'take_photo': 1.8,
    'return_home': 1.8,
    'follow': 2.0,
    'charge': 2.8,
    'idle': 0.6,
}


@dataclass(frozen=True, slots=True)
class PlanningProblem:
    task_key: str
    name: str
    description: str
    robots: tuple[PlannerRobot, ...]
    tasks: tuple[PlannerTask, ...]
    location_tokens: tuple[str, ...]


class LinearQPlanner:
    def __init__(
        self,
        *,
        learning_rate: float = 0.045,
        gamma: float = 0.92,
        epsilon_start: float = 0.35,
        epsilon_end: float = 0.04,
    ):
        self.learning_rate = learning_rate
        self.gamma = gamma
        self.epsilon_start = epsilon_start
        self.epsilon_end = epsilon_end
        self.weights = np.zeros(16, dtype=np.float64)

    def train(self, problem: PlanningProblem, *, episodes: int, seed: int) -> dict:
        rng = random.Random(seed)
        episode_returns: list[float] = []

        for episode_index in range(max(episodes, 1)):
            epsilon = self._resolve_epsilon(episode_index, max(episodes, 1))
            state = self._initial_state(problem, rng, stochastic=True)
            total_reward = 0.0
            steps = 0

            while steps < len(problem.tasks) + 2:
                actions = self._enumerate_actions(problem, state)
                if not actions:
                    break

                if rng.random() < epsilon:
                    action = rng.choice(actions)
                else:
                    action = self._select_best_action(problem, state, actions)

                features = self._build_features(problem, state, action)
                next_state, reward, done = self._transition(problem, state, action, rng, stochastic=True)
                total_reward += reward

                next_actions = [] if done else self._enumerate_actions(problem, next_state)
                target = reward
                if next_actions:
                    target += self.gamma * max(self._q_value(problem, next_state, next_action) for next_action in next_actions)

                prediction = float(np.dot(self.weights, features))
                td_error = target - prediction
                self.weights += self.learning_rate * td_error * features

                state = next_state
                steps += 1
                if done:
                    break

            episode_returns.append(total_reward)

        return {
            'episodes': int(max(episodes, 1)),
            'train_return_mean': float(np.mean(episode_returns[-min(len(episode_returns), 30):])),
            'train_return_std': float(np.std(episode_returns[-min(len(episode_returns), 30):])),
        }

    def plan(self, problem: PlanningProblem, *, seed: int) -> dict:
        rng = random.Random(seed)
        state = self._initial_state(problem, rng, stochastic=False)
        trace: list[PlannerStepTrace] = []
        total_reward = 0.0
        total_cost = 0.0

        while True:
            actions = self._enumerate_actions(problem, state)
            if not actions:
                break

            action = self._select_best_action(problem, state, actions)
            state, reward, done, step_trace = self._transition_with_trace(problem, state, action, rng)
            trace.append(step_trace)
            total_reward += reward
            total_cost += step_trace.estimated_cost
            if done:
                break

        return {
            'trace': trace,
            'estimated_total_cost': round(total_cost, 3),
            'estimated_total_reward': round(total_reward, 3),
            'completed_task_count': len(trace),
        }

    def evaluate_baseline(self, problem: PlanningProblem, *, seed: int) -> dict:
        rng = random.Random(seed)
        state = self._initial_state(problem, rng, stochastic=False)
        trace: list[PlannerStepTrace] = []
        total_reward = 0.0
        total_cost = 0.0

        while True:
            actions = self._enumerate_actions(problem, state)
            if not actions:
                break

            action = min(
                actions,
                key=lambda candidate: (
                    candidate.task_index,
                    candidate.team_indices,
                ),
            )

            state, reward, done, step_trace = self._transition_with_trace(problem, state, action, rng)
            trace.append(step_trace)
            total_reward += reward
            total_cost += step_trace.estimated_cost
            if done:
                break

        return {
            'trace': trace,
            'estimated_total_cost': round(total_cost, 3),
            'estimated_total_reward': round(total_reward, 3),
        }

    def _resolve_epsilon(self, episode_index: int, total_episodes: int) -> float:
        if total_episodes <= 1:
            return self.epsilon_end
        ratio = episode_index / max(total_episodes - 1, 1)
        return self.epsilon_start + (self.epsilon_end - self.epsilon_start) * ratio

    def _initial_state(self, problem: PlanningProblem, rng: random.Random, *, stochastic: bool) -> PlannerState:
        battery_levels: list[float] = []
        location_indices: list[int] = []
        for robot in problem.robots:
            battery = robot.battery_level
            if stochastic:
                battery = max(35.0, min(100.0, battery + rng.uniform(-8.0, 8.0)))
            battery_levels.append(round(battery, 2))
            location_indices.append(problem.location_tokens.index(robot.location_token))
        return PlannerState(
            completed_mask=0,
            robot_battery_levels=tuple(battery_levels),
            robot_location_indices=tuple(location_indices),
        )

    def _enumerate_actions(self, problem: PlanningProblem, state: PlannerState) -> list[PlannerAction]:
        ready_task_indices = self._ready_task_indices(problem, state.completed_mask)
        actions: list[PlannerAction] = []

        for task_index in ready_task_indices:
            task = problem.tasks[task_index]
            candidate_robot_indices = [
                index
                for index, robot in enumerate(problem.robots)
                if robot.robot_type in task.allowed_robot_types
                and state.robot_battery_levels[index] >= self._minimum_battery_requirement(task)
            ]
            for team in combinations(candidate_robot_indices, task.required_count):
                actions.append(PlannerAction(task_index=task_index, team_indices=tuple(team)))

        return actions

    def _ready_task_indices(self, problem: PlanningProblem, completed_mask: int) -> list[int]:
        ready: list[int] = []
        for index, task in enumerate(problem.tasks):
            if completed_mask & (1 << index):
                continue
            if all(completed_mask & (1 << predecessor_index) for predecessor_index in task.predecessors):
                ready.append(index)
        return ready

    def _select_best_action(self, problem: PlanningProblem, state: PlannerState, actions: list[PlannerAction]) -> PlannerAction:
        return max(
            actions,
            key=lambda action: (
                self._q_value(problem, state, action),
                -self._estimate_action_cost(problem, state, action),
                problem.tasks[action.task_index].task_id,
            ),
        )

    def _q_value(self, problem: PlanningProblem, state: PlannerState, action: PlannerAction) -> float:
        return float(np.dot(self.weights, self._build_features(problem, state, action)))

    def _build_features(self, problem: PlanningProblem, state: PlannerState, action: PlannerAction) -> np.ndarray:
        task = problem.tasks[action.task_index]
        completed_count = state.completed_mask.bit_count()
        total_task_count = len(problem.tasks)
        travel_cost = self._estimate_travel_cost(problem, state, action)
        duration_cost = self._estimate_duration_cost(task)
        batteries = [state.robot_battery_levels[index] for index in action.team_indices]
        average_battery = float(sum(batteries) / max(len(batteries), 1))
        min_battery = float(min(batteries))
        unlock_count = float(sum(
            1 for successor_index in task.successors
            if all(
                ((state.completed_mask | (1 << action.task_index)) & (1 << predecessor_index))
                for predecessor_index in problem.tasks[successor_index].predecessors
            )
        ))
        ready_count = float(len(self._ready_task_indices(problem, state.completed_mask)))

        command_flags = {
            'navigate': 1.0 if 'navigate' in task.command_sequence else 0.0,
            'search': 1.0 if 'search' in task.command_sequence else 0.0,
            'place': 1.0 if 'place' in task.command_sequence else 0.0,
            'broadcast': 1.0 if 'broadcast' in task.command_sequence else 0.0,
            'guide': 1.0 if 'guide' in task.command_sequence or 'handle_hazard' in task.command_sequence else 0.0,
        }

        features = np.array([
            1.0,
            completed_count / max(total_task_count, 1),
            (total_task_count - completed_count) / max(total_task_count, 1),
            ready_count / max(total_task_count, 1),
            action.task_index / max(total_task_count - 1, 1),
            task.required_count / max(len(problem.robots), 1),
            average_battery / 100.0,
            min_battery / 100.0,
            travel_cost / 5.0,
            duration_cost / 10.0,
            unlock_count / max(total_task_count, 1),
            command_flags['navigate'],
            command_flags['search'],
            command_flags['place'],
            command_flags['broadcast'],
            command_flags['guide'],
        ], dtype=np.float64)
        return features

    def _transition(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        action: PlannerAction,
        rng: random.Random,
        *,
        stochastic: bool,
    ) -> tuple[PlannerState, float, bool]:
        next_state, reward, done, _trace = self._execute_action(problem, state, action, rng, stochastic=stochastic)
        return next_state, reward, done

    def _transition_with_trace(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        action: PlannerAction,
        rng: random.Random,
    ) -> tuple[PlannerState, float, bool, PlannerStepTrace]:
        return self._execute_action(problem, state, action, rng, stochastic=False)

    def _execute_action(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        action: PlannerAction,
        rng: random.Random,
        *,
        stochastic: bool,
    ) -> tuple[PlannerState, float, bool, PlannerStepTrace]:
        task = problem.tasks[action.task_index]
        travel_cost = self._estimate_travel_cost(problem, state, action, stochastic=stochastic, rng=rng)
        duration_cost = self._estimate_duration_cost(task, stochastic=stochastic, rng=rng)
        total_cost = travel_cost + duration_cost

        new_battery_levels = list(state.robot_battery_levels)
        new_location_indices = list(state.robot_location_indices)
        target_location_index = problem.location_tokens.index(task.location_token)

        for robot_index in action.team_indices:
            battery_drop = total_cost * 6.0
            if stochastic:
                battery_drop *= rng.uniform(0.92, 1.08)
            new_battery_levels[robot_index] = max(0.0, round(new_battery_levels[robot_index] - battery_drop, 2))
            new_location_indices[robot_index] = target_location_index

        next_completed_mask = state.completed_mask | (1 << action.task_index)
        done = next_completed_mask.bit_count() == len(problem.tasks)
        unlock_bonus = 1.6 * sum(
            1 for successor_index in task.successors
            if all(next_completed_mask & (1 << predecessor_index) for predecessor_index in problem.tasks[successor_index].predecessors)
        )
        low_battery_penalty = 0.03 * sum(max(0.0, 30.0 - new_battery_levels[index]) for index in action.team_indices)
        reward = 11.0 + unlock_bonus - total_cost - low_battery_penalty
        if done:
            reward += 18.0

        next_state = PlannerState(
            completed_mask=next_completed_mask,
            robot_battery_levels=tuple(new_battery_levels),
            robot_location_indices=tuple(new_location_indices),
        )
        trace = PlannerStepTrace(
            task_id=task.task_id,
            task_description=task.description,
            location_token=task.location_token,
            team_labels=tuple(problem.robots[index].label for index in action.team_indices),
            abstract_skills=task.abstract_skills,
            command_sequence=task.command_sequence,
            estimated_cost=round(total_cost, 3),
        )
        return next_state, reward, done, trace

    def _estimate_action_cost(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        action: PlannerAction,
    ) -> float:
        return self._estimate_travel_cost(problem, state, action) + self._estimate_duration_cost(problem.tasks[action.task_index])

    def _estimate_travel_cost(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        action: PlannerAction,
        *,
        stochastic: bool = False,
        rng: random.Random | None = None,
    ) -> float:
        task = problem.tasks[action.task_index]
        target_location_index = problem.location_tokens.index(task.location_token)
        total = 0.0
        for robot_index in action.team_indices:
            same_location = state.robot_location_indices[robot_index] == target_location_index
            cost = 0.35 if same_location else 1.25
            if stochastic and rng is not None:
                cost *= rng.uniform(0.9, 1.15)
            total += cost
        return total / max(len(action.team_indices), 1)

    def _estimate_duration_cost(
        self,
        task: PlannerTask,
        *,
        stochastic: bool = False,
        rng: random.Random | None = None,
    ) -> float:
        total = 0.0
        for command in task.command_sequence:
            duration = SKILL_DURATION_BY_COMMAND.get(command, 2.2)
            if stochastic and rng is not None:
                duration *= rng.uniform(0.88, 1.12)
            total += duration
        return total

    def _minimum_battery_requirement(self, task: PlannerTask) -> float:
        return min(85.0, 18.0 + self._estimate_duration_cost(task) * 6.0)


class LinearPPOPlanner(LinearQPlanner):
    def __init__(
        self,
        *,
        actor_learning_rate: float = 0.018,
        critic_learning_rate: float = 0.025,
        clip_ratio: float = 0.2,
        gae_lambda: float = 0.95,
        update_epochs: int = 14,
        entropy_coef: float = 0.01,
        rollout_batch_size: int = 20,
    ):
        super().__init__()
        self.actor_learning_rate = actor_learning_rate
        self.critic_learning_rate = critic_learning_rate
        self.clip_ratio = clip_ratio
        self.gae_lambda = gae_lambda
        self.update_epochs = update_epochs
        self.entropy_coef = entropy_coef
        self.rollout_batch_size = rollout_batch_size
        self.actor_weights = np.zeros(16, dtype=np.float64)
        self.critic_weights = np.zeros(8, dtype=np.float64)

    def train(self, problem: PlanningProblem, *, episodes: int, seed: int) -> dict:
        rng = random.Random(seed)
        batch_size = max(1, min(self.rollout_batch_size, episodes))
        episode_returns: list[float] = []

        total_episodes = max(episodes, 1)
        completed_episodes = 0
        while completed_episodes < total_episodes:
            rollout_samples: list[dict] = []
            batch_episode_count = min(batch_size, total_episodes - completed_episodes)

            for _ in range(batch_episode_count):
                samples, episode_return = self._collect_episode(problem, rng)
                rollout_samples.extend(samples)
                episode_returns.append(episode_return)
                completed_episodes += 1

            if rollout_samples:
                self._update_from_rollout(rollout_samples)

        return {
            'episodes': int(total_episodes),
            'train_return_mean': float(np.mean(episode_returns[-min(len(episode_returns), 30):])),
            'train_return_std': float(np.std(episode_returns[-min(len(episode_returns), 30):])),
        }

    def plan(self, problem: PlanningProblem, *, seed: int) -> dict:
        rng = random.Random(seed)
        state = self._initial_state(problem, rng, stochastic=False)
        trace: list[PlannerStepTrace] = []
        total_reward = 0.0
        total_cost = 0.0

        while True:
            actions = self._enumerate_actions(problem, state)
            if not actions:
                break

            action = self._select_policy_action(problem, state, actions, deterministic=True)
            state, reward, done, step_trace = self._transition_with_trace(problem, state, action, rng)
            trace.append(step_trace)
            total_reward += reward
            total_cost += step_trace.estimated_cost
            if done:
                break

        return {
            'trace': trace,
            'estimated_total_cost': round(total_cost, 3),
            'estimated_total_reward': round(total_reward, 3),
            'completed_task_count': len(trace),
        }

    def _collect_episode(self, problem: PlanningProblem, rng: random.Random) -> tuple[list[dict], float]:
        state = self._initial_state(problem, rng, stochastic=True)
        trajectory: list[dict] = []
        episode_return = 0.0

        while True:
            actions = self._enumerate_actions(problem, state)
            if not actions:
                break

            state_features = self._build_state_features(problem, state)
            action_feature_matrix = np.stack([self._build_features(problem, state, action) for action in actions])
            logits = action_feature_matrix @ self.actor_weights
            probabilities = self._softmax(logits)
            action_index = self._sample_from_probabilities(probabilities, rng)
            action = actions[action_index]
            value = float(np.dot(self.critic_weights, state_features))
            log_prob = float(np.log(max(probabilities[action_index], 1e-9)))

            next_state, reward, done = self._transition(problem, state, action, rng, stochastic=True)
            episode_return += reward

            trajectory.append({
                'state_features': state_features,
                'action_features': action_feature_matrix,
                'selected_action_index': action_index,
                'reward': reward,
                'value': value,
                'log_prob': log_prob,
                'done': done,
            })

            state = next_state
            if done:
                break

        self._annotate_advantages(trajectory)
        return trajectory, episode_return

    def _annotate_advantages(self, trajectory: list[dict]) -> None:
        running_advantage = 0.0
        next_value = 0.0
        for index in reversed(range(len(trajectory))):
            sample = trajectory[index]
            mask = 0.0 if sample['done'] else 1.0
            delta = sample['reward'] + self.gamma * next_value * mask - sample['value']
            running_advantage = delta + self.gamma * self.gae_lambda * running_advantage * mask
            sample['advantage'] = running_advantage
            sample['return'] = running_advantage + sample['value']
            next_value = sample['value']

    def _update_from_rollout(self, samples: list[dict]) -> None:
        advantages = np.array([sample['advantage'] for sample in samples], dtype=np.float64)
        advantage_mean = float(np.mean(advantages))
        advantage_std = float(np.std(advantages)) + 1e-8
        normalized_advantages = (advantages - advantage_mean) / advantage_std

        for epoch_index in range(self.update_epochs):
            actor_gradient = np.zeros_like(self.actor_weights)
            critic_gradient = np.zeros_like(self.critic_weights)

            for sample_index, sample in enumerate(samples):
                advantage = float(normalized_advantages[sample_index])
                action_feature_matrix = sample['action_features']
                selected_action_index = sample['selected_action_index']
                state_features = sample['state_features']

                logits = action_feature_matrix @ self.actor_weights
                probabilities = self._softmax(logits)
                new_log_prob = float(np.log(max(probabilities[selected_action_index], 1e-9)))
                ratio = math.exp(new_log_prob - sample['log_prob'])
                unclipped = ratio * advantage
                clipped_ratio = min(max(ratio, 1.0 - self.clip_ratio), 1.0 + self.clip_ratio)
                clipped = clipped_ratio * advantage

                use_policy_gradient = unclipped <= clipped
                if use_policy_gradient:
                    expected_features = probabilities @ action_feature_matrix
                    log_prob_gradient = action_feature_matrix[selected_action_index] - expected_features
                    actor_gradient += ratio * advantage * log_prob_gradient

                entropy_gradient = self._entropy_gradient(action_feature_matrix, probabilities)
                actor_gradient += self.entropy_coef * entropy_gradient

                predicted_value = float(np.dot(self.critic_weights, state_features))
                critic_gradient += (predicted_value - sample['return']) * state_features

            actor_gradient /= max(len(samples), 1)
            critic_gradient /= max(len(samples), 1)
            self.actor_weights += self.actor_learning_rate * actor_gradient
            self.critic_weights -= self.critic_learning_rate * critic_gradient

    def _select_policy_action(
        self,
        problem: PlanningProblem,
        state: PlannerState,
        actions: list[PlannerAction],
        *,
        deterministic: bool,
    ) -> PlannerAction:
        feature_matrix = np.stack([self._build_features(problem, state, action) for action in actions])
        logits = feature_matrix @ self.actor_weights
        if deterministic:
            return actions[int(np.argmax(logits))]
        probabilities = self._softmax(logits)
        return actions[int(np.random.choice(len(actions), p=probabilities))]

    @staticmethod
    def _softmax(logits: np.ndarray) -> np.ndarray:
        shifted = logits - np.max(logits)
        exp = np.exp(shifted)
        denom = np.sum(exp)
        if denom <= 0:
            return np.full_like(exp, 1.0 / len(exp))
        return exp / denom

    @staticmethod
    def _sample_from_probabilities(probabilities: np.ndarray, rng: random.Random) -> int:
        threshold = rng.random()
        cumulative = 0.0
        for index, probability in enumerate(probabilities):
            cumulative += float(probability)
            if cumulative >= threshold:
                return index
        return len(probabilities) - 1

    def _build_state_features(self, problem: PlanningProblem, state: PlannerState) -> np.ndarray:
        ready_count = len(self._ready_task_indices(problem, state.completed_mask))
        completed_ratio = state.completed_mask.bit_count() / max(len(problem.tasks), 1)
        avg_battery = float(np.mean(state.robot_battery_levels)) / 100.0
        min_battery = float(np.min(state.robot_battery_levels)) / 100.0
        std_battery = float(np.std(state.robot_battery_levels)) / 100.0
        unique_locations = len(set(state.robot_location_indices)) / max(len(problem.location_tokens), 1)
        return np.array([
            1.0,
            completed_ratio,
            1.0 - completed_ratio,
            ready_count / max(len(problem.tasks), 1),
            avg_battery,
            min_battery,
            std_battery,
            unique_locations,
        ], dtype=np.float64)

    def _entropy_gradient(self, action_feature_matrix: np.ndarray, probabilities: np.ndarray) -> np.ndarray:
        expected_features = probabilities @ action_feature_matrix
        entropy_gradient = np.zeros(action_feature_matrix.shape[1], dtype=np.float64)
        log_probabilities = np.log(np.maximum(probabilities, 1e-9))
        entropy = -np.sum(probabilities * log_probabilities)
        if entropy <= 1e-9:
            return entropy_gradient

        for action_index in range(len(probabilities)):
            log_prob_gradient = action_feature_matrix[action_index] - expected_features
            entropy_gradient += -probabilities[action_index] * (log_probabilities[action_index] + 1.0) * log_prob_gradient
        return entropy_gradient


class CentralizedRLPlannerService:
    def __init__(self, catalog: StaticCatalog, runtime: BackendRuntime):
        self.catalog = catalog
        self.runtime = runtime

    def plan_task_graph(
        self,
        task_key: str,
        *,
        algorithm: str = 'linear_q',
        episodes: int = 320,
        seed: int = 7,
    ) -> tuple[int, dict]:
        task_entry = self.catalog.get_task_graph(task_key)
        if task_entry is None:
            return 404, {'error': f'Unknown task graph: {task_key}'}

        problem, error_message = self._build_problem(task_key, task_entry)
        if problem is None:
            return 400, {'error': error_message or 'Failed to build planning problem'}

        planner, planner_name = self._build_algorithm(algorithm)
        if planner is None:
            return 400, {'error': f'Unknown planning algorithm: {algorithm}'}

        training_summary = planner.train(problem, episodes=max(episodes, 1), seed=seed)
        rl_plan = planner.plan(problem, seed=seed)
        heuristic_plan = planner.evaluate_baseline(problem, seed=seed)
        allocation = self._build_skill_allocation(problem, rl_plan['trace'], task_key)

        estimated_cost = rl_plan['estimated_total_cost']
        baseline_cost = heuristic_plan['estimated_total_cost']
        improvement = round(baseline_cost - estimated_cost, 3)

        allocation_payload = {
            'name': allocation['name'],
            'description': (
                f"{planner_name} allocation | estimated_cost={estimated_cost} | "
                f"baseline_cost={baseline_cost} | improvement={improvement}"
            ),
            'data': allocation['data'],
            'planner_metrics': {
                **training_summary,
                'algorithm': planner_name,
                'rl_estimated_total_cost': estimated_cost,
                'rl_estimated_total_reward': rl_plan['estimated_total_reward'],
                'baseline_estimated_total_cost': baseline_cost,
                'baseline_estimated_total_reward': heuristic_plan['estimated_total_reward'],
                'estimated_improvement': improvement,
            },
            'planner_trace': [
                {
                    'task_id': step.task_id,
                    'task_description': step.task_description,
                    'team_labels': list(step.team_labels),
                    'location_token': step.location_token,
                    'abstract_skills': list(step.abstract_skills),
                    'command_sequence': list(step.command_sequence),
                    'estimated_cost': step.estimated_cost,
                }
                for step in rl_plan['trace']
            ],
        }

        message_id = str(uuid.uuid4())
        self.runtime.set_latest_skill_allocation(task_key, message_id, allocation_payload, status='rl_generated')
        self.runtime.broadcast_message(
            'planner',
            f'Centralized RL Planner ({planner_name}): {task_key}',
            {
                'task_key': task_key,
                'message_id': message_id,
                'planner': planner_name,
                'metrics': allocation_payload['planner_metrics'],
            },
            'outgoing',
        )

        return 200, {
            'status': 'planned',
            'planner': planner_name,
            'task_graph': task_key,
            'message_id': message_id,
            'episodes': training_summary['episodes'],
            'allocation': allocation_payload,
            'metrics': allocation_payload['planner_metrics'],
        }

    def _build_problem(self, task_key: str, task_entry: dict) -> tuple[PlanningProblem | None, str | None]:
        robots = self._resolve_robot_inventory()
        if not robots:
            return None, 'No configured robots available for centralized planning'

        task_graph = task_entry.get('data', {}).get('task_graph') or {}
        nodes = task_graph.get('nodes', [])
        edges = task_graph.get('edges', [])
        if not nodes:
            return None, 'Task graph does not contain any nodes'

        predecessors_by_task_id: dict[str, list[str]] = {}
        successors_by_task_id: dict[str, list[str]] = {}
        for edge in edges:
            from_task = edge.get('from') or edge.get('from_node_id')
            to_task = edge.get('to') or edge.get('to_node_id')
            if not from_task or not to_task:
                continue
            predecessors_by_task_id.setdefault(str(to_task), []).append(str(from_task))
            successors_by_task_id.setdefault(str(from_task), []).append(str(to_task))

        tasks: list[PlannerTask] = []
        task_index_by_id: dict[str, int] = {}
        location_tokens = {'base'}
        for raw_node in nodes:
            task_id = str(raw_node.get('task_id') or raw_node.get('id') or '').strip()
            if not task_id:
                continue

            required_skills = raw_node.get('required_skills') or []
            if not required_skills:
                continue

            requirement_shapes = {
                (
                    tuple(str(robot_type) for robot_type in skill.get('assigned_robot_type', [])),
                    self._parse_required_count(skill.get('assigned_robot_count')),
                )
                for skill in required_skills
            }
            if len(requirement_shapes) != 1:
                return None, f'Task {task_id} has heterogeneous required_skills; baseline RL planner expects one robot team shape per node'

            allowed_types, required_count = next(iter(requirement_shapes))
            if not allowed_types:
                return None, f'Task {task_id} does not define any assigned_robot_type'

            location_token = str(raw_node.get('location') or task_id)
            location_tokens.add(location_token)
            tasks.append(PlannerTask(
                task_id=task_id,
                description=str(raw_node.get('description') or task_id),
                location_token=location_token,
                abstract_skills=tuple(str(skill.get('skill_name') or '') for skill in required_skills),
                command_sequence=tuple(
                    self._map_abstract_skill_to_command(
                        str(skill.get('skill_name') or ''),
                        str(raw_node.get('description') or ''),
                    )
                    for skill in required_skills
                ),
                allowed_robot_types=tuple(allowed_types),
                required_count=required_count,
                predecessors=(),
                successors=(),
            ))
            task_index_by_id[task_id] = len(tasks) - 1

        normalized_tasks: list[PlannerTask] = []
        for task in tasks:
            predecessor_indices = tuple(
                sorted(
                    task_index_by_id[task_id]
                    for task_id in predecessors_by_task_id.get(task.task_id, [])
                    if task_id in task_index_by_id
                )
            )
            successor_indices = tuple(
                sorted(
                    task_index_by_id[task_id]
                    for task_id in successors_by_task_id.get(task.task_id, [])
                    if task_id in task_index_by_id
                )
            )
            normalized_tasks.append(PlannerTask(
                task_id=task.task_id,
                description=task.description,
                location_token=task.location_token,
                abstract_skills=task.abstract_skills,
                command_sequence=task.command_sequence,
                allowed_robot_types=task.allowed_robot_types,
                required_count=task.required_count,
                predecessors=predecessor_indices,
                successors=successor_indices,
            ))

        return PlanningProblem(
            task_key=task_key,
            name=str(task_entry.get('name') or task_key),
            description=str(task_entry.get('description') or ''),
            robots=tuple(robots),
            tasks=tuple(normalized_tasks),
            location_tokens=tuple(sorted(location_tokens)),
        ), None

    def _resolve_robot_inventory(self) -> list[PlannerRobot]:
        robots_by_label: dict[str, PlannerRobot] = {}
        for configured in self.runtime.configured_agents:
            label = str(configured.get('label') or '').strip()
            if not label:
                continue
            robots_by_label[label] = PlannerRobot(
                label=label,
                robot_type=str(configured.get('type') or 'Unknown'),
                battery_level=float(configured.get('battery_level') or 100.0),
                location_token='base',
            )

        for node in self.runtime.latest_world_state.get('nodes', []):
            properties = node.get('properties') or {}
            label = str(properties.get('label') or '').strip()
            if not label or label not in robots_by_label:
                continue
            robots_by_label[label] = PlannerRobot(
                label=label,
                robot_type=str(properties.get('type') or robots_by_label[label].robot_type),
                battery_level=float(properties.get('battery_level') or robots_by_label[label].battery_level),
                location_token=str(properties.get('location_label') or robots_by_label[label].location_token),
            )

        return sorted(robots_by_label.values(), key=lambda robot: (robot.robot_type, robot.label))

    def _build_skill_allocation(
        self,
        problem: PlanningProblem,
        trace: list[PlannerStepTrace],
        task_key: str,
    ) -> dict:
        allocation_data: dict[str, dict] = {}
        time_step = 0

        for step in trace:
            for skill_index, command_name in enumerate(step.command_sequence):
                commands_for_time_step: dict[str, dict] = {}
                for robot_label in step.team_labels:
                    commands_for_time_step[robot_label] = {
                        'skill': command_name,
                        'params': {
                            'planner_task_id': step.task_id,
                            'planner_task_description': step.task_description,
                            'location_token': step.location_token,
                            'abstract_skill': step.abstract_skills[skill_index],
                            'estimated_cost': step.estimated_cost,
                        },
                    }
                allocation_data[str(time_step)] = commands_for_time_step
                time_step += 1

        return {
            'name': f'RL Centralized Allocation - {problem.name}',
            'description': f'Generated from task graph {task_key} by a centralized linear-Q planner',
            'data': allocation_data,
        }

    @staticmethod
    def _parse_required_count(value) -> int:
        try:
            parsed = int(value)
            return max(parsed, 1)
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _build_algorithm(algorithm: str) -> tuple[LinearQPlanner | LinearPPOPlanner | None, str]:
        normalized = str(algorithm).strip().lower()
        if normalized in {'linear_q', 'q', 'q_learning'}:
            return LinearQPlanner(), 'centralized_rl_linear_q'
        if normalized in {'ppo', 'linear_ppo'}:
            return LinearPPOPlanner(), 'centralized_rl_linear_ppo'
        return None, normalized

    @staticmethod
    def _map_abstract_skill_to_command(skill_name: str, description: str) -> str:
        normalized = skill_name.strip().lower()
        description_lower = description.lower()

        if normalized.startswith('take_off'):
            return 'take_off'
        if normalized.startswith('land'):
            return 'land'
        if normalized.startswith('navigate') or normalized.startswith('patrol'):
            return 'navigate'
        if normalized.startswith('search') or normalized.startswith('perceive') or normalized.startswith('analyze'):
            return 'search'
        if normalized.startswith('broadcast') or normalized.startswith('report'):
            return 'broadcast'
        if normalized.startswith('place'):
            return 'place'
        if 'fire_extinguisher' in normalized or 'hazard' in normalized or 'suppress' in description_lower:
            return 'handle_hazard'
        if normalized.startswith('rescue') or 'evacuation' in normalized or 'evacuate' in description_lower:
            return 'guide'
        if normalized.startswith('take_photo') or 'photo' in normalized:
            return 'take_photo'
        if normalized.startswith('follow'):
            return 'follow'
        if normalized.startswith('charge'):
            return 'charge'
        if normalized.startswith('return_home'):
            return 'return_home'
        return 'navigate'
