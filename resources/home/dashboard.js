export default {
  template: '<div class="grid-stack home-grid" @keydown="keyMove"><slot /></div>',
  props: {layouts: Object, editing: Boolean, serial: Number, revision: Number},
  emits: ['commit', 'visibility', 'cardSize'],
  mounted() {
    this.visible = new IntersectionObserver(entries => {
      for (const e of entries) this.$emit('visibility', {id: e.target.dataset.instance, visible: e.isIntersecting});
    });
    this.sizes = new ResizeObserver(entries => {
      for (const {target, contentRect} of entries) {
        const large = contentRect.width >= 560 && contentRect.height >= 360;
        if (target.dataset.large !== String(large)) {
          target.dataset.large = String(large);
          this.$emit('cardSize', {id: target.dataset.instance, large});
        }
      }
    });
    this.engine = GridStack.init({
      column: 24, cellHeight: 40, margin: 4, auto: false, float: true, animate: false,
      staticGrid: true, draggable: {handle: '.home-drag-handle', cancel: 'button,input,textarea,select,.q-btn'},
      resizable: {handles: 'e,s,se'},
    }, this.$el);
    this.engine.on('dragstart resizestart', () => { this.dragging = true; });
    this.engine.on('dragstop resizestop', () => {
      this.dragging = false;
      // GridStack finalizes the other nodes before the next animation frame.
      this.pending = true;
      requestAnimationFrame(() => this.commit());
    });
    this.observer = new ResizeObserver(() => this.sync());
    this.observer.observe(this.$el);
    this.sync();
  },
  beforeUnmount() {
    this.observer.disconnect();
    this.sizes.disconnect();
    this.visible.disconnect();
    this.engine.destroy(false);
    this.engine = null;
  },
  watch: {
    serial() { this.pending = false; this.$nextTick(() => this.sync(true)); },
    editing() { this.$nextTick(() => this.sync(true)); },
  },
  methods: {
    sync(force = false) {
      if (!this.engine || this.pending || this.dragging || !this.layouts) return;
      const width = this.$el.clientWidth;
      if (!width) return;
      const cols = width >= 1600 ? 24 : width >= 1200 ? 18 : width >= 900 ? 12 : width >= 600 ? 6 : 1;
      if (!force && cols === this.columns) return;
      this.columns = cols;
      const layout = this.layouts[cols];
      const elements = new Map(Array.from(this.$el.children, el => [el.dataset.instance, el]));
      const grid = this.engine;
      grid.batchUpdate();
      for (const node of [...grid.engine.nodes]) {
        if (!elements.has(node.id)) {
          this.visible.unobserve(node.el);
          this.sizes.unobserve(node.el);
          grid.removeWidget(node.el, false, false);
        }
      }
      grid.column(cols, 'none');
      for (const item of layout) {
        const el = elements.get(item.id);
        if (el && !el.gridstackNode) {
          grid.makeWidget(el, {...item, minW: +el.dataset.minW, maxW: +el.dataset.maxW,
                               minH: +el.dataset.minH, maxH: +el.dataset.maxH});
          this.visible.observe(el);
          this.sizes.observe(el);
        }
      }
      grid.load(layout.map(item => ({...item})), false);
      grid.batchUpdate(false);
      grid.setStatic(!this.editing);
    },
    commit() {
      if (!this.engine) return;
      this.pending = true;
      this.engine.setStatic(true);
      const layout = this.engine.getGridItems().map(el => {
        const {id, x, y, w, h} = el.gridstackNode;
        return {id, x, y, w, h};
      });
      this.$emit('commit', {columns: this.columns, revision: this.revision, layout});
    },
    keyMove(e) {
      if (!this.editing || this.pending || !['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].includes(e.key)) return;
      const control = e.target.closest('[data-grid-action="move"]');
      if (!control) return;
      e.preventDefault();
      const el = control.closest('.grid-stack-item');
      const n = el.gridstackNode;
      const dx = Number(e.key === 'ArrowRight') - Number(e.key === 'ArrowLeft');
      const dy = Number(e.key === 'ArrowDown') - Number(e.key === 'ArrowUp');
      this.engine.update(el, {x: Math.max(0, Math.min(this.columns - n.w, n.x + dx)), y: Math.max(0, n.y + dy)});
      this.commit();
    },
  },
};
