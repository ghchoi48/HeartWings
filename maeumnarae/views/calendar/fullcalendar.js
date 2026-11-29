const seoul = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Seoul", year: "numeric", month: "2-digit", day: "2-digit",
});

function eventContent({ event, timeText }) {
  const label = document.createElement("span");
  label.textContent = [timeText, event.title].filter(Boolean).join(" ");
  for (const [icon, description] of event.extendedProps.icons || []) {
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
  template: '<div @dblclick="doubleClick"></div>',
  props: {
    compact: Boolean, anchor: String, selected: String, view: String,
    events: Array, hidden: Array, markers: Object,
  },
  mounted() {
    this.calendar = new FullCalendar.Calendar(this.$el, {
      initialDate: this.anchor, initialView: this.view, headerToolbar: false,
      timeZone: "Asia/Seoul", locale: "ko", firstDay: 0, fixedWeekCount: false,
      hiddenDays: this.hidden, height: this.compact ? "auto" : "min(72vh, 780px)",
      events: this.events, nowIndicator: !this.compact, dayMaxEvents: 4,
      selectable: !this.compact, selectMinDistance: 6, 
      colorScheme: this.scheme(), eventContent,
      dayCellTopContent: info => this.dayLabel(info),
      dateClick: info => this.$emit("pick", info.dateStr.slice(0, 10)),
      select: info => {
        this.calendar.unselect();
        this.$emit("create", {start: info.startStr, end: info.endStr, allDay: info.allDay});
      },
      eventClick: info => this.$emit("open", info.event.id),
      eventAllow: (drop, event) => !this.pendingMove && drop.allDay === event.allDay,
      eventDrop: info => this.move(info), eventResize: info => this.move(info),
      datesSet: () => this.reportPeriod(),
    });
    this.calendar.render();
    this.themeObserver = new MutationObserver(() => {
      if (this.calendar.getOption("colorScheme") !== this.scheme())
        this.calendar.setOption("colorScheme", this.scheme());
    });
    this.themeObserver.observe(document.body, { attributes: true, attributeFilter: ["class"] });
  },
  beforeUnmount() {
    this.themeObserver.disconnect();
    this.calendar.destroy();
    this.calendar = null;
  },
  watch: {
    anchor: "navigate", view: "navigate",
    events(value, previous) {
      if (!this.compact && JSON.stringify(value) !== JSON.stringify(previous)) this.calendar.batchRendering(() => {
        this.calendar.removeAllEventSources();
        this.calendar.addEventSource(value);
      });
    },
    hidden(value, previous) {
      if (String(value) !== String(previous)) this.calendar.setOption("hiddenDays", value);
    },
    selected: "refreshLabels",
    markers(value, previous) {
      if (JSON.stringify(value) !== JSON.stringify(previous)) this.refreshLabels();
    },
  },
  methods: {
    scheme() { return document.body.classList.contains("body--dark") ? "dark" : "light"; },
    navigate() {
      if (this.calendar.view.type !== this.view) this.calendar.changeView(this.view, this.anchor);
      else this.calendar.gotoDate(this.anchor);
      this.reportPeriod();
    },
    reportPeriod() {
      if (this.compact || !this.calendar) return;
      const view = this.calendar.view;
      const period = {view: view.type, title: view.title, anchor: this.anchor,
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
      button.setAttribute("aria-pressed", String(day === this.selected));
      if (day === this.selected) button.className = "app-primary-soft rounded";
      button.style.padding = "0 4px";
      if (marker?.holiday || info.dow === 0) button.style.color = "#dc4545";
      else if (info.dow === 6) button.style.color = "#4686d8";
      button.textContent = info.dayNumberText;
      // Pointer clicks are handled by FullCalendar's dateClick; keyboard activation is native.
      button.onclick = e => { if (!e.detail) this.$emit("pick", day); };
      if (this.compact) {
        const dots = document.createElement("span");
        dots.style.cssText = "display:flex;justify-content:center;gap:2px;height:6px";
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
