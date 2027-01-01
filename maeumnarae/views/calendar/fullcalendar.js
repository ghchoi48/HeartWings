const seoul = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
});

function eventContent({ event, timeText, isPast }) {
  const label = document.createElement("span");
  label.style.paddingInlineStart = "4px";
  if (!event.allDay) label.className = "app-calendar-timed-label";
  if (!event.allDay && event.end) {
    label.dataset.endTime = event.end.getTime();
    label.classList.toggle("app-calendar-past-text", event.end.getTime() <= Date.now());
  } else {
    label.classList.toggle("app-calendar-past-text", isPast);
  }
  label.textContent = [timeText, event.title].filter(Boolean).join(" ");
  const { icons = [], isCounselingEvent } = event.extendedProps;
  if (isCounselingEvent && event.title && icons.length) label.append("\u00a0\u00a0");
  for (const [icon, description] of icons) {
    const node = document.createElement("span");
    node.className = "material-icons";
    node.style.cssText = "font-size:1em;vertical-align:middle";
    node.setAttribute("role", "img");
    node.setAttribute("aria-label", description);
    node.title = description;
    node.textContent = icon;
    label.append(node);
  }
  return {domNodes: [label]};
}

export default {
  template: '<div class="app-calendar" @dblclick="doubleClick" @wheel="wheel"></div>',
  props: {
    compact: Boolean, anchor: String, selected: String, view: String,
    events: Array, hidden: Array, markers: Object,
    headingId: Number, epoch: Number, sequence: Number,
  },
  computed: {
    position() { return [this.epoch, this.sequence, this.view, this.anchor, this.selected]; },
  },
  mounted() {
    this.localAnchor = this.anchor;
    this.localSelected = this.selected;
    this.localEpoch = this.epoch;
    this.localSequence = this.sequence;
    this.calendar = new FullCalendar.Calendar(this.$el, {
      initialDate: this.anchor, initialView: this.view, headerToolbar: false,
      timeZone: "Asia/Seoul", locale: "ko", firstDay: 0, fixedWeekCount: false,
      hiddenDays: this.hidden, height: this.compact ? "auto" : "min(72vh, 780px)",
      events: this.events, nowIndicator: !this.compact, dayMaxEvents: 4,
      selectable: !this.compact, selectMinDistance: 6,
      colorScheme: this.scheme(), eventContent,
      dayCellClass: "app-calendar-date", dayLaneClass: "app-calendar-date", listDayHeaderClass: "app-calendar-date",
      dayCellTopClass: this.compact ? "app-calendar-widget-day" : "",
      dayCellTopInnerClass: this.compact ? "app-calendar-widget-indicator" : "",
      listDayHeaderDidMount: ({ el }) => this.markDate(el),
      dayCellTopContent: info => this.dayLabel(info),
      dateClick: info => this.$emit("pick", info.dateStr.slice(0, 10)),
      select: info => {
        this.calendar.unselect();
        this.$emit("create", {start: info.startStr, end: info.endStr, allDay: info.allDay});
      },
      eventClick: info => this.$emit("open", info.event.id),
      eventAllow: (drop, event) => !this.pendingMove && drop.allDay === event.allDay,
      eventDrop: info => this.move(info), eventResize: info => this.move(info),
      datesSet: () => {
        this.markSelectedDay();
        this.reportPeriod();
      },
    });
    this.calendar.render();
    if (!this.compact) this.pastEventTimer = setInterval(() => {
      const now = Date.now();
      for (const label of this.$el.querySelectorAll("[data-end-time]")) {
        label.classList.toggle("app-calendar-past-text", Number(label.dataset.endTime) <= now);
      }
    }, 60000);
    this.themeObserver = new MutationObserver(() => {
      if (this.calendar.getOption("colorScheme") !== this.scheme())
        this.calendar.setOption("colorScheme", this.scheme());
    });
    this.themeObserver.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  },
  beforeUnmount() {
    clearInterval(this.pastEventTimer);
    this.themeObserver.disconnect();
    this.calendar.destroy();
    this.calendar = null;
  },
  watch: {
    position: "syncPosition",
    events(value, previous) {
      if (!this.compact && JSON.stringify(value) !== JSON.stringify(previous)) this.calendar.batchRendering(() => {
        this.calendar.removeAllEventSources();
        this.calendar.addEventSource(value);
      });
    },
    hidden(value, previous) {
      if (String(value) !== String(previous)) this.calendar.setOption("hiddenDays", value);
    },
    markers(value, previous) {
      if (JSON.stringify(value) !== JSON.stringify(previous)) this.refreshLabels();
    },
  },
  methods: {
    wheel(event) {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
          !event.deltaY || Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
      const direction = Math.sign(event.deltaY);
      const now = performance.now();
      if (this.wheelDirection !== direction || now - this.lastWheelTime > 160) {
        this.wheelHandled = false;
        this.wheelDistance = 0;
        this.wheelScrolling = false;
      }
      this.wheelDirection = direction;
      this.lastWheelTime = now;
      // A gesture that starts inside a scrollable timetable should finish there.
      if (!this.wheelHandled) {
        for (let el = event.target; el && el !== this.$el; el = el.parentElement) {
          if (el.scrollHeight <= el.clientHeight + 1) continue;
          const remaining = direction > 0 ? el.scrollHeight - el.clientHeight - el.scrollTop : el.scrollTop;
          if (remaining > 1 && /^(auto|scroll)$/.test(getComputedStyle(el).overflowY)) {
            this.wheelScrolling = true;
            break;
          }
        }
      }
      if (this.wheelScrolling) return;
      event.preventDefault();
      if (this.wheelHandled) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? this.$el.clientHeight : 1;
      this.wheelDistance += Math.abs(event.deltaY) * unit;
      if (this.wheelDistance >= 32) {
        this.wheelHandled = true;
        if (this.compact) this.$emit(direction > 0 ? "next" : "previous");
        else this.shift(direction);
      }
    },
    shift(direction) {
      const day = new Date(this.localAnchor + "T00:00:00Z");
      const view = this.calendar.view.type;
      if (view === "dayGridMonth") day.setUTCMonth(day.getUTCMonth() + direction, 1);
      else if (view === "timeGridDay") {
        do { day.setUTCDate(day.getUTCDate() + direction); } while (this.hidden.includes(day.getUTCDay()));
      } else day.setUTCDate(day.getUTCDate() + 7 * direction);
      if (day.getUTCFullYear() < 2 || day.getUTCFullYear() > 9998) {
        this.$emit("limit");
        return;
      }
      this.localSequence++;
      this.localAnchor = this.localSelected = day.toISOString().slice(0, 10);
      this.calendar.gotoDate(this.localAnchor);
      this.reportPeriod();
    },
    markDate(cell) {
      cell.toggleAttribute("data-app-selected-day", cell.dataset.date === this.localSelected);
    },
    markSelectedDay() {
      const day = this.localSelected;
      const cells = this.$el.querySelectorAll(`.app-calendar-date[data-app-selected-day], .app-calendar-date[data-date="${day}"]`);
      for (const cell of cells) this.markDate(cell);
      const buttons = this.$el.querySelectorAll(`button[aria-pressed="true"], button[aria-label="${day}"]`);
      for (const button of buttons) button.setAttribute("aria-pressed", String(button.getAttribute("aria-label") === day));
    },
    scheme() { return document.body.classList.contains("body--dark") ? "dark" : "light"; },
    syncPosition() {
      // A server navigation starts a new epoch. Within it, ignore acknowledgments
      // for earlier clicks while the browser is already displaying a later period.
      if (this.epoch === this.localEpoch && this.sequence < this.localSequence) return;
      const moved = this.localAnchor !== this.anchor;
      this.localEpoch = this.epoch;
      this.localSequence = this.sequence;
      this.localAnchor = this.anchor;
      this.localSelected = this.selected;
      if (this.calendar.view.type !== this.view) this.calendar.changeView(this.view, this.anchor);
      else if (moved) this.calendar.gotoDate(this.anchor);
      this.markSelectedDay();
      this.reportPeriod();
    },
    reportPeriod() {
      if (this.compact || !this.calendar) return;
      const view = this.calendar.view;
      const heading = getHtmlElement(this.headingId);
      if (heading && heading.textContent !== view.title) heading.textContent = view.title;
      const period = {view: view.type, anchor: this.localAnchor, epoch: this.localEpoch, sequence: this.localSequence,
        start: seoul.format(view.activeStart), end: seoul.format(view.activeEnd)};
      const key = JSON.stringify(period);
      if (key === this.lastPeriod) return;
      this.lastPeriod = key;
      this.$emit("period", period);
    },
    refreshLabels() {
      this.calendar.setOption("dayCellTopContent", info => this.dayLabel(info));
    },
    dayLabel(info) {
      const day = seoul.format(info.date);
      const marker = this.markers[day];
      const button = document.createElement("button");
      button.type = "button";
      button.setAttribute("aria-label", day);
      button.setAttribute("aria-pressed", String(day === this.localSelected));
      button.style.padding = this.compact ? "0" : "0 4px";
      if (info.isToday) {
        button.style.color = "var(--app-primary-text)";
        if (this.compact) button.setAttribute("aria-current", "date");
      } else if (marker?.holiday || info.dow === 0) button.style.color = "var(--app-destructive)";
      else if (info.dow === 6) button.style.color = "var(--app-info)";
      button.textContent = info.dayNumberText;
      // Pointer clicks are handled by FullCalendar's dateClick; keyboard activation is native.
      button.onclick = e => { if (!e.detail) this.$emit("pick", day); };
      if (this.compact) {
        const dots = document.createElement("span");
        dots.className = "app-calendar-widget-dots";
        for (const [color, past] of marker?.dots || []) {
          const dot = document.createElement("i");
          dot.style.cssText = "width:5px;height:5px;border-radius:50%";
          dot.style.backgroundColor = color;
          dot.style.opacity = past ? "0.6" : "1";
          dots.append(dot);
        }
        button.append(dots);
      }
      return {domNodes: [button]};
    },
    doubleClick(event) {
      if (this.compact || this.view !== "dayGridMonth" || event.target.closest("[data-event-id], [role=button]")) return;
      const cell = event.target.closest("[data-date]");
      if (cell) this.$emit("create", {start: cell.dataset.date, allDay: true});
    },
    move(info) {
      if (this.pendingMove) { info.revert(); return; }
      this.pendingMove = info.revert;
      this.$emit("reschedule", {id: info.event.id, start: info.event.startStr,
        end: info.event.endStr, allDay: info.event.allDay,
        oldStart: info.oldEvent.startStr, oldEnd: info.oldEvent.endStr});
    },
    finishMove(success) {
      if (!success && this.pendingMove) this.pendingMove();
      this.pendingMove = null;
    },
  },
};
