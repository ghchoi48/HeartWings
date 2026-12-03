"""Keep the table highlight in sync with the record displayed in its detail view."""

from nicegui import binding, ui


def bind_current_row(table: ui.table, view, attribute: str = 'selected') -> None:
    binding.bind_from(table, 'selected', view, attribute, backward=lambda record: (
        [{'id': record.id}] if record is not None and record.id is not None else []
    ))
