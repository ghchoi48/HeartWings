"""Common metadata and loading hooks for bundled home widgets."""

from abc import ABC, abstractmethod

from nicegui import ui


def masked_name(name: str) -> str:
    """한 글자 이름과 두 글자 이름도 전체가 노출되지 않게 한다."""
    if len(name) <= 1:
        return '○' if name else ''
    if len(name) == 2:
        return name[0] + '○'
    return name[0] + '○' * (len(name) - 2) + name[-1]


class BuiltinWidget(ABC):
    min_size = (1, 4)
    max_size = (24, 40)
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
