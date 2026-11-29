"""Common metadata and loading hooks for bundled home widgets."""

from abc import ABC, abstractmethod


class BuiltinWidget(ABC):
    min_size = (1, 4)
    max_size = (24, 40)
    topics = ()
    initial_load = None
    refresh_seconds = 0

    def __init__(self, context):
        self.context = context

    @abstractmethod
    def build(self):
        """Mount content once for this instance."""
