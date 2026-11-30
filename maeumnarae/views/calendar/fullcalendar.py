"""Native NiceGUI wrapper for the bundled FullCalendar renderer."""
from nicegui.element import Element


class FullCalendar(Element, component='fullcalendar.js'):
    views = {'month': 'dayGridMonth', 'week': 'timeGridWeek', 'day': 'timeGridDay', 'list': 'listWeek'}

    def __init__(self, anchor, *, compact=False):
        super().__init__()
        self.classes('w-full min-w-0')
        self._props.update(compact=compact, anchor=str(anchor), selected=str(anchor),
                           view=self.views['month'], events=[], hidden=[], markers={})

    def navigate(self, anchor, selected, mode):
        self._props.update(anchor=str(anchor), selected=str(selected), view=self.views[mode])
        self.update()

    def configure(self, anchor, selected, mode='month', hidden=(), events=(), markers=None):
        self._props.update(hidden=list(hidden), events=list(events), markers=markers or {})
        self.navigate(anchor, selected, mode)
