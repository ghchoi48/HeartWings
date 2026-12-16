"""Search controls that filter during IME composition without losing input."""

from nicegui import ui


def _on_composing_input(field: ui.input | ui.select, update: str) -> None:
    field.on('input', js_handler=f'''event => {{
        if (event.target?.matches('input') &&
            (event.isComposing || event.target.qComposing)) {{
            const field = getElement({field.id});
            const value = event.target.value;
            {update}
        }}
    }}''')


def search_input(*args, **kwargs) -> ui.input:
    field = ui.input(*args, **kwargs)
    _on_composing_input(field, 'field.inputValue = value;')
    return field


def search_select(*args, **kwargs) -> ui.select:
    field = ui.select(*args, **kwargs).props('input-debounce=0')
    _on_composing_input(field, '''const select = field.$refs.qRef;
            select.updateInputValue(value, true);
            select.filter(value);''')
    return field
