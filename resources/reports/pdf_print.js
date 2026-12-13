export default {
  template: `<iframe title="PDF 인쇄" aria-hidden="true" tabindex="-1"
    style="position:fixed; bottom:0; right:0; width:1px; height:1px; border:0; opacity:0; pointer-events:none"
    @load="openPrintDialog" @error="$emit('unavailable')"></iframe>`,
  emits: ['unavailable'],
  data() {
    return {pdfUrl: null};
  },
  methods: {
    printPdf(encoded) {
      if (navigator.pdfViewerEnabled === false) {
        this.$emit('unavailable');
        return;
      }
      const binary = atob(encoded);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      if (this.pdfUrl) URL.revokeObjectURL(this.pdfUrl);
      this.pdfUrl = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
      this.$el.src = this.pdfUrl;
    },
    openPrintDialog() {
      if (!this.pdfUrl || !this.$el.isConnected) return;
      try {
        this.$el.contentWindow.focus();
        this.$el.contentWindow.print();
      } catch {
        this.$emit('unavailable');
      }
    },
  },
  beforeUnmount() {
    if (this.pdfUrl) URL.revokeObjectURL(this.pdfUrl);
  },
};
