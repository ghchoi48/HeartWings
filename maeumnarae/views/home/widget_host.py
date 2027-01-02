"""Lifetime of one built-in widget inside a persistent NiceGUI card."""

import asyncio
from functools import partial
from time import monotonic

from nicegui import background_tasks, binding, ui, run


class SharedRequests:
    def __init__(self):
        self.pending = {}

    async def fetch(self, operation, *args):
        key = (operation, args)
        if key not in self.pending:
            task = asyncio.create_task(run.io_bound(operation, *args))
            self.pending[key] = task

            def finished(result):
                self.pending.pop(key, None)
                if not result.cancelled():
                    result.exception()

            task.add_done_callback(finished)
        return await asyncio.shield(self.pending[key])

    def cancel(self):
        for task in self.pending.values():
            task.cancel()


@binding.bindable_dataclass(bindable_fields=['hide_names'])
class WidgetContext:
    instance_id: str
    home: object
    teachers: object
    on_calendar: object
    on_open: object
    on_open_linked: object
    is_active: object
    fetch: object
    calendar_window: object = None
    hide_names: bool = True
    on_goals: object = None
    save_options: object = None


class WidgetCard:
    def __init__(self, definition, context, remove):
        self.view = definition(context)
        self.context = context
        self.visible = False
        self.mounted = False
        self.last_refresh = 0
        self.versions = None
        self.task = None
        self.topic_names = definition.topics
        with ui.element('div').classes('grid-stack-item').props(f'data-instance={context.instance_id}') as self.element:
            self.element.props(f'data-min-w={definition.min_size[0]} data-min-h={definition.min_size[1]} '
                               f'data-max-w={definition.max_size[0]} data-max-h={definition.max_size[1]}')
            with ui.card().classes('grid-stack-item-content home-widget rounded-2xl p-3 gap-2').props(
                    f'data-kind={definition.kind}'):
                with ui.row().classes('home-widget-header w-full items-center flex-nowrap gap-1'):
                    with ui.element('span').classes('home-edit-control home-drag-handle').props(
                            f'tabindex=0 role=button data-grid-action=move aria-label="{definition.title} 위치 이동"'):
                        ui.icon('drag_indicator')
                    ui.label(definition.title).classes('widget-title min-w-0 truncate font-bold')
                    ui.space()
                    self.actions = ui.row().classes('widget-actions items-center flex-nowrap gap-1')
                    if hasattr(self.view, 'open_settings'):
                        ui.button(icon='edit', on_click=self.view.open_settings).classes('home-edit-control').props(
                            f'flat round dense aria-label="{definition.title} 설정"')
                    ui.button(icon='delete_outline', on_click=partial(remove, context.instance_id)).classes(
                        'home-edit-control').props(f'flat round dense color=negative aria-label="{definition.title} 삭제"')
                self.body = ui.column().classes('home-widget-content w-full gap-2')
        if not self.view.initial_load:
            self.mount()

    def mount(self):
        if self.mounted:
            return
        with self.actions:
            if hasattr(self.view, 'build_header_actions'):
                self.view.build_header_actions()
        with self.body:
            self.view.build()
        self.mounted = True

    def data_versions(self):
        database = self.context.home.database
        versions = database.topic_versions(self.topic_names)
        # 학생 이름과 학급은 일지 수정 없이도 바뀔 수 있다.
        if 'journal' in self.topic_names:
            versions += (database.student_revision,)
        if (key := getattr(self.view, 'refresh_key', None)) is not None:
            versions += (key,)
        return versions

    def update(self):
        active = self.context.is_active() and self.visible
        if timer := getattr(self.view, 'timer', None):
            timer.active = active
        if not active:
            return
        self.mount()
        initial = self.view.initial_load
        if not initial or self.task or getattr(self.view, 'editor_open', False) or getattr(self.view, 'busy', False):
            return
        versions = (self.data_versions(), getattr(self.view, 'large', None))
        period = self.view.refresh_seconds
        if self.versions == versions and not (period and monotonic() - self.last_refresh >= period):
            return
        with self.body:
            self.task = background_tasks.create(self.refresh(initial, versions))

    async def refresh(self, initial, versions):
        try:
            if self.versions is None:
                callback = getattr(self.view, initial)
            else:
                callback = getattr(self.view, 'refresh_periodically', self.view.reload)
            with self.body:
                await callback()
            if self.context.is_active():
                # A successful NEIS refresh writes the calendar cache itself.
                # Only acknowledge changes already included in this card's result.
                if self.view.kind == 'calendar':
                    database = self.context.home.database
                    topics = self.data_versions()
                    if self.view.local_revision == database.shared_write_revision:
                        versions = topics, versions[1]
                self.versions = versions
        finally:
            self.last_refresh = monotonic()
            self.task = None

    def cancel(self):
        if self.task:
            self.task.cancel()

    def delete(self):
        self.cancel()
        self.element.delete()
