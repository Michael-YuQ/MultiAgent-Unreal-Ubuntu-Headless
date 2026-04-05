from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PlannerRobot:
    label: str
    robot_type: str
    battery_level: float
    location_token: str


@dataclass(frozen=True, slots=True)
class PlannerTask:
    task_id: str
    description: str
    location_token: str
    abstract_skills: tuple[str, ...]
    command_sequence: tuple[str, ...]
    allowed_robot_types: tuple[str, ...]
    required_count: int
    predecessors: tuple[int, ...]
    successors: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlannerAction:
    task_index: int
    team_indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlannerState:
    completed_mask: int
    robot_battery_levels: tuple[float, ...]
    robot_location_indices: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class PlannerStepTrace:
    task_id: str
    task_description: str
    location_token: str
    team_labels: tuple[str, ...]
    abstract_skills: tuple[str, ...]
    command_sequence: tuple[str, ...]
    estimated_cost: float

