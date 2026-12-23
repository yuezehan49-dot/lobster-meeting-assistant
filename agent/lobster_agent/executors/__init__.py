from __future__ import annotations

from typing import Callable, Dict

from .base import ExecutionResult, TaskContext
from .meeting_create import execute_meeting_create
from .meeting_join import execute_meeting_join
from .meeting_open import execute_meeting_open
from .movie_play import execute_movie_play

EXECUTORS: Dict[str, Callable[[TaskContext], ExecutionResult]] = {
    "movie_play": execute_movie_play,
    "meeting_open": execute_meeting_open,
    "meeting_join": execute_meeting_join,
    "meeting_create": execute_meeting_create,
}
