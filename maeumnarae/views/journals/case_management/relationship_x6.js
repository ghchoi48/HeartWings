// X6 uses plain objects for cell lookup. "~" is outside the domain ID alphabet.
function cellId(key) {
  return Object.hasOwn(Object.prototype, key) ? "~" + key : key;
}

// Coordinates are relative to the 156 x 96 selection area. Only text attributes carry user data.
function memberShape(n) {
  const markup = [], attrs = {};
  function add(tagName, selector, values) {
    markup.push({tagName, selector, className: "family-" + selector});
    attrs[selector] = values;
  }
  add("rect", "body", {rx: 12, ry: 12, fill: "transparent", stroke: "none", strokeWidth: 0});
  function symbol(selector, r, stroke) {
    const style = {stroke, strokeWidth: 2.4, fill: "var(--x6-paper)"};
    if (n.symbol === "male") add("rect", selector, {...style, x: 78-r, y: 32-r, width: 2*r, height: 2*r});
    else if (n.symbol === "female") add("circle", selector, {...style, cx: 78, cy: 32, r});
    else add("path", selector, {...style, d: "M78 " + (32-r-2) + " L" + (80+r) + " 32 L78 " +
      (34+r) + " L" + (76-r) + " 32 Z"});
  }
  const color = n.client ? "var(--x6-accent)" : "var(--x6-ink)";
  if (n.client) symbol("client", 25, color);
  symbol("symbol", 20, color);
  if (n.deceased) add("path", "death", {d: "M67 21 L89 43 M89 21 L67 43",
    stroke: "var(--conflict, #bd4941)", strokeWidth: 3, fill: "none"});
  const text = {refX: 0, refY: 0, textAnchor: "middle", textVerticalAnchor: "middle",
    fontSize: 13, fill: "var(--x6-ink)"};
  const title = n.label + (n.age == null ? "" : "  " + n.age + "세");
  add("text", "nameText", {...text, x: 78, y: 69, text: title, fill: color, fontSize: 15, fontWeight: 700});
  add("text", "details", {...text, x: 78, y: 88, text: [n.relation, n.living].filter(Boolean).join(" · ")});
  return {markup, attrs};
}

function resourceShape(n) {
  const markup = [], attrs = {};
  function add(tagName, selector, values) {
    markup.push({tagName, selector, className: "eco-" + selector});
    attrs[selector] = values;
  }
  const color = "var(--eco-color)";
  add("ellipse", "body", {cx: 78, cy: 48, rx: 78, ry: 48, stroke: color, strokeWidth: n.fixed ? 3 : 1.8,
    fill: n.fixed ? "color-mix(in srgb, var(--eco-color) 10%, var(--x6-paper))" : "var(--x6-paper)"});
  const text = {refX: 0, refY: 0, x: 78, textAnchor: "middle", textVerticalAnchor: "middle"};
  if (n.fixed) {
    add("ellipse", "inner", {cx: 78, cy: 48, rx: 71, ry: 41, stroke: color, strokeWidth: 1.5, fill: "none"});
  } else {
    const d = n.icon.map(line => "M" + line.map(([x, y]) => [78+x, 22+y]).join(" L")).join(" ");
    add("path", "icon", {d, fill: "none", stroke: color, strokeWidth: 2, strokeLinejoin: "round", strokeLinecap: "round"});
  }
  add("text", "label", {...text, y: n.fixed ? 40 : 48, text: n.label, fontSize: n.fixed ? 21 : 15,
                        fontWeight: 700, fill: "var(--x6-ink)"});
  add("text", "caption", {...text, y: n.fixed ? 65 : 69, text: n.fixed ? "중심" : n.caption,
                          fontSize: 13, fontWeight: 600, fill: color});
  return {markup, attrs};
}

function diagramEdge(e) {
  const markup = [{tagName: "path", selector: "line", className: "diagram-hit"}];
  const attrs = {line: {connection: true, stroke: "var(--x6-accent)", strokeWidth: 14, opacity: 0,
                        fill: "none", pointerEvents: "stroke", targetMarker: null}};
  const colors = {plain: "var(--family-line)", emotion: "var(--family-emotion)",
    conflict: "var(--conflict, #bd4941)", support: "var(--x6-accent)"};
  e.strokes.forEach(({points, tone, width, dash, filled}, i) => {
    const d = "M" + points.join(" L");
    const selector = "stroke" + i;
    markup.push({tagName: "path", selector, className: "diagram-ink"});
    attrs[selector] = {d, fill: filled ? colors[tone] : "none", stroke: colors[tone], strokeWidth: width,
                       strokeLinejoin: "round", strokeDasharray: dash.join(" ") || "none"};
    if (tone !== "plain") {
      markup.push({tagName: "path", selector: "hit" + i, className: "diagram-ink"});
      attrs["hit" + i] = {d, fill: "none", stroke: "transparent", strokeWidth: 12, pointerEvents: "stroke"};
    }
  });
  e.tags.forEach(({at, text}, i) => {
    markup.push({tagName: "text", selector: "tag" + i, className: "diagram-ink"});
    attrs["tag" + i] = {x: at[0], y: at[1], text, textAnchor: "middle", textVerticalAnchor: "middle",
      fontSize: 13, paintOrder: "stroke", strokeWidth: 5, stroke: "var(--x6-paper)", fill: "var(--x6-ink)"};
  });
  return {shape: "edge", id: cellId(e.id), data: {key: e.id}, zIndex: 0, markup, attrs,
    source: {...e.path[0]}, target: {...e.path.at(-1)}, vertices: e.path.slice(1, -1).map(p => ({...p}))};
}

// X6 owns the inner div. Vue updates the surrounding status and the input snapshot.
export default {
  template: `
    <div class="relationship-x6" role="region" aria-label="관계 도식" tabindex="0"
         @keydown="keyboard" @mousedown.capture="focusCanvas">
      <div ref="canvas" style="position:absolute;inset:0"></div>
      <div v-if="diagram.editable && diagram.nodes.length === (diagram.nodes[0]?.fixed ? 1 : 0)"
           class="map-start" :class="{'has-center':diagram.nodes.length}" @mousedown.stop>
        <strong>{{ diagram.nodes.length ? "주변 사람과 기관을 추가해 주세요." : "가족 구성원을 추가해 주세요." }}</strong>
        <div class="map-start-links">
          <button type="button" @click="action('create')">{{ diagram.nodes.length ? "자원 추가" : "구성원 추가" }}</button>
          <button type="button" @click="action('import')">학생 가족 정보에서 불러오기</button>
        </div>
      </div>
      <div v-if="tools" class="map-float" :style="tools.style" @mousedown.stop @keydown.stop>
        <button type="button" @click="command('edit')">편집</button>
        <button v-if="tools.node && diagram.nodes.length > 1" type="button" @click="action('link')">연결</button>
        <button v-if="!tools.fixed" type="button" @click="command('delete')">삭제</button>
      </div>
      <div v-if="failure || hint || diagram.error" role="alert">{{ failure || hint || diagram.error }}</div>
      <span class="absolute-bottom-right q-ma-sm text-caption" style="pointer-events:none"
            aria-live="polite">{{ scaleLabel }}</span>
    </div>`,
  props: { bundle: String, diagram: Object, grid: Number },
  emits: ["selectCell", "selection", "moveNode", "resync", "action", "failed"],
  data() {
    return {failure: "", hint: "", scaleLabel: "", tools: null, gridVisible: true};
  },
  async mounted() {
    try {
      // The versioned local UMD module is evaluated once, even across dialog mounts.
      await import(this.bundle);
      if (this.closed) return;
      this.observer = new ResizeObserver(() => this.resize());
      this.observer.observe(this.$el);
      this.resize();
      if (!this.graph) this.mountTimer = setTimeout(() => this.resize(), 120);
    } catch {
      this.release();
      this.failure = "도식을 열지 못했습니다. 다시 열어 주세요.";
      this.$emit("failed");
    }
  },
  beforeUnmount() {
    this.release();
  },
  watch: {
    "diagram.frame"() {
      if (this.graph) this.renderDiagram();
    },
  },
  methods: {
    release() {
      clearTimeout(this.mountTimer);
      this.closed = true;
      clearTimeout(this.timer);
      this.resolveMove?.(false);
      this.observer?.disconnect();
      this.graph?.off();
      this.graph?.dispose();
      this.graph = this.observer = this.drag = this.connection = this.borders = null;
    },
    resize() {
      if (this.closed) return;
      const {clientWidth: w, clientHeight: h} = this.$el;
      if (!w || !h) return;
      if (!this.graph) {
        this.createGraph(w, h);
        this.renderDiagram();
      } else if (w !== this.width || h !== this.height) {
        const {tx, ty} = this.graph.translate();
        this.graph.resize(w, h);
        this.graph.translate(tx + (w - this.width) / 2, ty + (h - this.height) / 2);
      }
      this.width = w;
      this.height = h;
      this.placeTools();
    },
    createGraph(width, height) {
      const graph = this.graph = new window.X6.Graph({
        container: this.$refs.canvas, width, height, async: false, autoResize: false, grid: 1,
        panning: {enabled: true, eventTypes: ["leftMouseDown"]},
        mousewheel: {enabled: true, modifiers: ["ctrl", "meta"], zoomAtMousePosition: true,
                     minScale: 0.05, maxScale: 3},
        scaling: {min: 0.001, max: 3},
        connecting: {
          allowLoop: false, allowEdge: false, allowNode: false, allowBlank: false,
          highlight: true, snap: {radius: 58},
          validateMagnet: () => this.diagram.editable && !this.pending && !this.drag,
          validateConnection: ({sourceCell, targetCell, sourcePort, targetPort}) =>
            !this.cancelled && !!sourcePort && !!targetPort && sourceCell !== targetCell,
          createEdge: () => {
            this.hint = "다른 항목의 연결점에 놓으세요.";
            this.tools = null;
            this.cancelled = false;
            this.connection = graph.createEdge({attrs: {line: {
              stroke: "var(--x6-accent)", strokeWidth: 2, strokeDasharray: "6 4", targetMarker: null,
            }}});
            return this.connection;
          },
        },
        interacting: {
          nodeMovable: ({cell}) => this.diagram.editable && !this.pending && !cell.getData()?.fixed,
          edgeMovable: false, edgeLabelMovable: false, vertexMovable: false,
        },
      });
      if (this.diagram.editable) graph.use(new window.X6.Snapline({enabled: true, tolerance: 5}));
      graph.on("scale", this.drawGrid);
      graph.on("translate", this.drawGrid);
      graph.on("cell:click", ({cell, e}) => this.select(cell, e.ctrlKey || e.metaKey || e.shiftKey));
      graph.on("cell:dblclick", ({cell}) => this.action("edit", {key: cell.getData()?.key}));
      graph.on("blank:dblclick", ({x, y}) => this.action("add", {x: Math.round(x), y: Math.round(y)}));
      graph.on("blank:click", () => this.select(null));
      graph.on("node:moving", ({node}) => this.preview(node));
      graph.on("node:moved", ({node}) => this.move(node));
      graph.on("edge:connected", ({edge, isNew}) => {
        if (!isNew || edge !== this.connection) return;
        const start = edge.getSourceCell()?.getData()?.key;
        const end = edge.getTargetCell()?.getData()?.key;
        const start_side = edge.getSourcePortId(), end_side = edge.getTargetPortId();
        this.connected = true;
        edge.remove();
        this.connected = false;
        this.hint = "";
        if (!this.cancelled && start && end) this.action("connect", {start, end, start_side, end_side});
      });
      graph.on("edge:removed", ({edge}) => {
        if (edge === this.connection) {
          this.connection = null;
          this.hint = this.connected || this.cancelled ? "" : "서로 다른 두 항목의 연결점을 이어 주세요.";
          this.placeTools();
        }
      });
      this.drawGrid();
    },
    showGrid(show) {
      this.gridVisible = show;
      if (this.graph) this.drawGrid();
    },
    drawGrid() {
      const {tx, ty} = this.graph.translate();
      const size = this.grid * this.graph.zoom();
      const percent = 100 * this.graph.zoom();
      this.scaleLabel = percent < 1 ? "<1%" : Math.round(percent) + "%";
      const style = this.$refs.canvas.style;
      this.placeTools();
      style.backgroundImage = !this.gridVisible || size < 5 ? "none" :
        "radial-gradient(circle at center, color-mix(in srgb, var(--x6-wire) 19%, transparent) 1px, transparent 1px)";
      style.backgroundSize = size + "px " + size + "px";
      style.backgroundPosition = (tx - size / 2) + "px " + (ty - size / 2) + "px";
    },
    renderDiagram() {
      const {instance, frame, nodes, edges} = this.diagram;
      const initial = this.instance !== instance || !this.graph.getNodes().length;
      if (initial) this.selected = new Set();
      const focused = this.$el.contains(document.activeElement);
      this.instance = instance;
      this.frame = frame;
      this.hint = "";
      this.pending = false;
      this.$el.removeAttribute("data-pending");
      this.drag = this.connection = null;
      clearTimeout(this.timer);
      const graph = this.graph;
      const sides = ["top", "right", "bottom", "left"];
      const cells = nodes.map(n => graph.createNode({
        id: cellId(n.id), shape: "rect", width: 156, height: 96, x: n.x - 78, y: n.y - 48, zIndex: 1,
        data: {key: n.id, fixed: n.fixed, category: n.category},
        ports: this.diagram.editable ? {
          groups: Object.fromEntries(sides.map(side => [side, {
            position: side, attrs: {circle: {r: 6, magnet: true, strokeWidth: 2}},
          }])),
          items: sides.map(side => ({id: side, group: side})),
        } : undefined,
        ...(n.symbol ? memberShape(n) : resourceShape(n)),
      }));
      for (const edge of edges) cells.push(graph.createEdge(diagramEdge(edge)));
      graph.resetCells(cells);
      this.drawBorders();
      for (const id of this.selected) if (!graph.getCellById(id)) this.selected.delete(id);
      for (const cell of cells) {
        const el = graph.findViewByCell(cell)?.container;
        el?.setAttribute("tabindex", "0");
        el?.setAttribute("role", "button");
        const key = cell.getData().key;
        const label = id => nodes.find(n => n.id === id)?.label || "";
        const edge = cell.isEdge() && edges.find(e => e.id === key);
        el?.setAttribute("aria-label", edge ? label(edge.start)+" · "+label(edge.end)+" 관계" : label(key));
        if (cell.isNode()) {
          const category = cell.getData().category;
          el?.classList.add(category ? "eco-node" : "family-node");
          if (category && !cell.getData().fixed) el?.classList.add("eco-resource");
          if (["teacher", "school", "online"].includes(category)) el?.classList.add("eco-learning");
          if (["medical", "welfare", "counseling"].includes(category)) el?.classList.add("eco-care");
          if (["friend", "community", "leisure"].includes(category)) el?.classList.add("eco-social");
        }
        if (this.selected.has(cell.id)) this.highlight(cell, true);
      }
      if (initial || this.diagram.fit || (this.resourceCount != null && nodes[0]?.fixed && nodes.length > this.resourceCount)) this.fit();
      this.resourceCount = nodes[0]?.fixed ? nodes.length : null;
      this.placeTools();
      if (focused) this.focusGraph();
      if (this.selectionAfterMove) {
        this.selectionAfterMove = false;
        this.notifySelection();
      }
      this.resolveMove?.(!this.diagram.error);
      this.resolveMove = null;
    },
    drawBorders() {
      this.borders?.remove();
      if (!this.diagram.households?.length) return;
      const make = name => document.createElementNS("http://www.w3.org/2000/svg", name);
      const layer = this.borders = make("g");
      layer.style.pointerEvents = "none";
      this.graph.view.stage.prepend(layer);
      for (const group of this.diagram.households) {
        const nodes = group.members.map(key => this.graph.getCellById(cellId(key)).position());
        const xs = nodes.map(p => p.x), ys = nodes.map(p => p.y);
        const x = Math.min(...xs)-4, y = Math.min(...ys)-10;
        const rect = make("rect");
        const box = {x, y, width: Math.max(...xs)+160-x, height: Math.max(...ys)+102-y, rx: 20};
        for (const [key, value] of Object.entries(box)) rect.setAttribute(key, value);
        rect.setAttribute("class", "family-border");
        const name = make("text");
        name.setAttribute("x", x + 18);
        name.setAttribute("y", y + 4);
        name.setAttribute("class", "family-group");
        name.textContent = "동거 " + group.number;
        layer.append(rect, name);
      }
    },
    fit() {
      if (!this.graph) return;
      this.resize();
      if (!this.diagram.bounds) return this.graph.centerPoint(0, 0);
      const [left, top, width, height] = this.diagram.bounds;
      const scale = Math.min(1, (this.$el.clientWidth - 40) / width, (this.$el.clientHeight - 40) / height);
      this.graph.zoomTo(Math.max(.001, scale));
      this.graph.centerPoint(left + width / 2, top + height / 2);
    },
    zoom(delta) {
      if (!this.graph || !Number.isFinite(delta)) return;
      this.graph.zoomTo(Math.min(3, Math.max(0.05, this.graph.zoom() + delta)));
    },
    focusCanvas(e) {
      if (!e.target.closest("button")) this.focusGraph();
    },
    selectKey(key) {
      this.select(key ? this.graph.getCellById(cellId(key)) : null);
    },
    placeTools() {
      this.tools = null;
      if (!this.$el.clientWidth || !this.diagram.editable || !this.graph || this.selected?.size !== 1 || this.drag || this.connection) return;
      const cell = this.selection()[0];
      if (!cell) return;
      const el = this.graph.findViewByCell(cell)?.container;
      if (!el) return;
      const r = el.getBoundingClientRect(), box = this.$el.getBoundingClientRect();
      if (r.right < box.left || r.left > box.right || r.top > box.bottom || r.bottom < box.top) return;
      const scale = box.width / this.$el.clientWidth;
      const half = (cell.isEdge() ? 54 : 80) * scale, height = 46 * scale;
      const cx = r.left + r.width/2, cy = r.top + r.height/2;
      const side = r.width/2 + half + 10;
      const above = r.height/2 + height/2 + 10;
      const occupied = Array.from(this.$refs.canvas.querySelectorAll(".x6-node"), n => n.getBoundingClientRect());
      const dx = cell.isEdge() ? half + 18 : side;
      for (const [x, y] of [[cx, cy-above], [cx, cy+above], [cx+dx, cy], [cx-dx, cy],
                            [cx+dx, cy-above], [cx-dx, cy-above], [cx+dx, cy+above], [cx-dx, cy+above]]) {
        if (x-half < box.left || x+half > box.right || y-height/2 < box.top || y+height/2 > box.bottom) continue;
        if (occupied.some(b => b.left < x+half && x-half < b.right && b.top < y+height/2 && y-height/2 < b.bottom)) continue;
        this.tools = {node: cell.isNode(), fixed: cell.getData().fixed,
          style: {left: (x-box.left)/scale+"px", top: (y-box.top-height/2)/scale+"px"}};
        break;
      }
    },
    focusGraph() {
      this.$el.focus({preventScroll: true});
    },
    highlight(cell, active) {
      if (cell.isEdge()) cell.attr("line/opacity", active ? .28 : 0);
      else if (!cell.getData().category) cell.attr("body/stroke", active ? "var(--x6-accent)" : "none");
      this.graph.findViewByCell(cell)?.container.setAttribute("aria-pressed", String(active));
    },
    selection() {
      return Array.from(this.selected, id => this.graph.getCellById(id));
    },
    select(cell, extend = false, notify = true) {
      if (this.pending || this.connection || (cell && !cell.getData()?.key)) return;
      this.hint = "";
      if (!extend) {
        for (const old of this.selection()) this.highlight(old, false);
        this.selected.clear();
      }
      if (!cell) {
        this.notifySelection();
        return;
      }
      if (this.selected.has(cell.id)) this.selected.delete(cell.id);
      else this.selected.add(cell.id);
      this.highlight(cell, this.selected.has(cell.id));
      if (notify) {
        this.$emit("selectCell", {frame: this.frame, key: cell.getData().key});
        this.notifySelection();
      } else this.selectionAfterMove = true;
    },
    notifySelection() {
      this.placeTools();
      const keys = this.selection().map(c => c.getData().key);
      this.$emit("selection", {frame: this.frame, keys});
    },
    action(action, args = {}) {
      if (!this.diagram.editable || this.pending || this.connection || this.drag) return;
      this.$emit("action", {frame: this.frame, action, ...args});
    },
    command(name) {
      if (!this.graph) return;
      this.focusGraph();
      const cells = this.selection();
      if (!cells.length) {
        this.hint = "먼저 항목이나 관계선을 선택하세요.";
        return;
      }
      if (name === "center") {
        const point = this.graph.model.getCellsBBox(cells).getCenter();
        this.graph.centerPoint(point.x, point.y);
      } else if (name === "edit") {
        if (cells.length === 1) this.action("edit", {key: cells[0].getData().key});
        else this.hint = "편집할 항목을 하나만 선택하세요.";
      } else if (name === "delete") {
        const keys = cells.filter(c => !c.getData().fixed).map(c => c.getData().key);
        if (keys.length) this.action("delete", {keys});
        else this.hint = "생태도의 중심은 삭제할 수 없습니다.";
      }
    },
    keyboard(e) {
      if (!this.graph || e.isComposing || e.target.closest("button,input,textarea,select,[contenteditable],[role=textbox]")) return;
      const key = e.key.toLowerCase();
      const mod = e.ctrlKey || e.metaKey;
      const id = e.target.closest("[data-cell-id]")?.getAttribute("data-cell-id");
      const focused = id && this.graph.getCellById(id);
      if (key === "escape") {
        if (this.connection || this.drag) {
          // End X6's mouse capture without committing a temporary edge or node position.
          const moving = !!this.drag;
          this.cancelled = true;
          this.drag = null;
          this.selectionAfterMove = false;
          this.$refs.canvas.dispatchEvent(new MouseEvent("mouseup", {bubbles: true, clientX: -100, clientY: -100}));
          if (moving) this.renderDiagram();
        }
        this.select(null);
      } else if (mod && key === "z") this.action(e.shiftKey ? "redo" : "undo");
      else if (e.ctrlKey && key === "y") this.action("redo");
      else if (key === "delete" || key === "backspace") this.command("delete");
      else if ((key === "enter" || key === " ") && focused) {
        this.select(focused, e.shiftKey || mod);
        if (key === "enter") this.command("edit");
      } else if (key === "enter") this.command("edit");
      else {
        const offset = {arrowleft: [-1,0], arrowright: [1,0], arrowup: [0,-1], arrowdown: [0,1]}[key];
        if (!offset || this.pending || this.drag || this.connection || !this.diagram.editable) return;
        if (focused && !this.selected.has(focused.id)) this.select(focused);
        const keys = this.movableKeys();
        if (!keys.length) return;
        const step = this.grid * (e.shiftKey ? 2 : 1);
        this.sendMove(keys, offset[0] * step, offset[1] * step);
      }
      e.preventDefault();
      e.stopPropagation();
    },
    movableKeys() {
      return this.selection().filter(c => c.isNode() && !c.getData().fixed).map(c => c.getData().key);
    },
    preview(node) {
      this.tools = null;
      if (!this.drag) {
        if (!this.selected.has(node.id)) this.select(node, false, false);
        const key = node.getData().key;
        const keys = [key, ...this.movableKeys().filter(k => k !== key)];
        const nodes = this.diagram.nodes.filter(n => keys.includes(n.id));
        this.drag = {keys, nodes, origin: nodes.find(n => n.id === key),
          edges: this.diagram.edges.filter(e => keys.includes(e.start) || keys.includes(e.end))};
      }
      const {x, y} = node.position();
      const {origin, nodes, keys, edges} = this.drag;
      const snap = n => Math.round(n / this.grid) * this.grid;
      const dx = snap(x + 78) - origin.x, dy = snap(y + 48) - origin.y;
      for (const n of nodes) this.graph.getCellById(cellId(n.id)).position(n.x + dx - 78, n.y + dy - 48);
      if (this.diagram.households?.length) this.drawBorders();
      for (const {id, start, end, path} of edges) {
        const edge = this.graph.getCellById(cellId(id));
        this.graph.findViewByCell(edge)?.container.classList.add("diagram-preview");
        const shift = p => ({x: p.x + dx, y: p.y + dy});
        if (keys.includes(start)) edge.setSource(shift(path[0]));
        if (keys.includes(end)) edge.setTarget(shift(path.at(-1)));
        if (keys.includes(start) && keys.includes(end)) edge.setVertices(path.slice(1, -1).map(shift));
      }
    },
    move(node) {
      const drag = this.drag;
      this.drag = null;
      if (!drag || drag.origin.id !== node.getData().key || this.pending) return;
      const {x, y} = node.position();
      this.sendMove(drag.keys, Math.round(x + 78 - drag.origin.x), Math.round(y + 48 - drag.origin.y));
    },
    sendMove([key, ...others], dx, dy) {
      if (!dx && !dy) return this.renderDiagram();
      this.pending = new Promise(resolve => { this.resolveMove = resolve; });
      this.$el.setAttribute("data-pending", "");
      this.$emit("moveNode", {key, others, dx, dy, frame: this.frame});
      this.timer = setTimeout(() => {
        this.resolveMove(false);
        this.renderDiagram();
        this.$emit("resync");
      }, 2000);
    },
    async settled() {
      if (this.pending && !await this.pending) return null;
      return this.drag || this.connection || this.closed || this.pending ? null : this.frame;
    },
  },
};
