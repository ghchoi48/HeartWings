"""Common metadata and loading hooks for bundled home widgets."""

from abc import ABC, abstractmethod

from nicegui import ui

from maeumnarae.views.home.dashboard_layout import MAX_COLUMNS


def masked_name(name: str) -> str:
    """이름의 모든 글자를 가린다."""
    return '○' * len(name)


class BuiltinWidget(ABC):
    min_size = (1, 4)
    max_size = (MAX_COLUMNS, 40)
    topics = ()
    initial_load = None
    refresh_seconds = 0

    def __init__(self, context):
        self.context = context

    def name_label(self, name: str, *, prefix: str = '') -> ui.label:
        hidden_name = prefix + masked_name(name)
        label = ui.label(hidden_name)
        if hasattr(self.context, 'hide_names'):
            label.bind_text_from(self.context, 'hide_names',
                                 backward=lambda hidden: hidden_name if hidden else prefix + name)
        return label

    @abstractmethod
    def build(self):
        """Mount content once for this instance."""
