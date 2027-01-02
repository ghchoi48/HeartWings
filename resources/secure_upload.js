function fileSize(bytes) {
  if (bytes < 1024) return `${bytes}B`;
  const mb = bytes >= 1024 ** 2;
  const amount = bytes / (mb ? 1024 ** 2 : 1024);
  return `${Number(amount.toFixed(1))}${mb ? "MB" : "KB"}`;
}

export default {
  props: {
    url: String, label: String, accept: String, successHint: String, formatHint: String, limitLabel: String,
    maxFileSize: Number, maxFiles: Number, multiple: Boolean, disable: Boolean,
  },
  template: `
    <q-uploader ref="qRef" class="secure-upload" flat no-thumbnails
        :url="uploadUrl" :accept="accept" :multiple="multiple" :readonly="disable"
        :max-file-size="maxFileSize" :max-files="maxFiles"
        @added="added" @rejected="rejected" @failed="failed" @removed="reset" @finish="finish">
      <template #header="scope">
        <q-uploader-add-trigger v-if="scope.canAddFiles" />
        <button type="button" class="upload-area"
            :data-state="scope.isUploading ? 'busy' : notice?.state"
            :disabled="disable || scope.isUploading"
            :aria-label="scope.canUpload ? '업로드' : scope.uploadedFiles.length ? '파일 선택 해제' : (label || '파일 선택')"
            :aria-describedby="$attrs.id + '-message'"
            @click="activate(scope)">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none"
              stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">
            <path v-if="scope.isUploading" class="upload-status-icon" d="M20 12a8 8 0 1 1-8-8"/>
            <path v-else-if="notice?.state === 'error'" class="upload-status-icon" d="M5 3h9l5 5v13H5z M14 3v5h5 M8 13h8 M8 17h6"/>
            <path v-else-if="notice?.state === 'done'" class="upload-status-icon" d="M5.5 12.5l4 4 9-9"/>
            <path class="upload-icon" d="M3 15.5v5h18v-5 M12 16.5v-13 M6 9.5l6-6 6 6"/>
          </svg>
          <span class="upload-message" :id="$attrs.id + '-message'" aria-live="polite" aria-atomic="true">
            <span class="upload-title">{{ scope.isUploading ? '파일을 확인하는 중입니다…' : notice?.title || label || '파일 선택 또는 끌어놓기' }}</span>
            <span class="upload-hint">{{ scope.isUploading ? summary : notice?.hint || conditions }}</span>
          </span>
          <span class="upload-drag">
            <span class="upload-title">여기에 파일을 놓으세요</span>
            <span class="upload-hint">놓으면 첨부할 파일을 확인합니다.</span>
          </span>
        </button>
        <button v-if="scope.canUpload" type="button" class="upload-clear" @click="scope.removeQueuedFiles">선택 취소</button>
      </template>
      <template #list></template>
    </q-uploader>
  `,
  data() {
    return { notice: null, summary: "", selection: "" };
  },
  computed: {
    formats() {
      return this.accept?.split(",").map(ext => ext.trim().replace(/^\./, "").toUpperCase()).join(" · ");
    },
    limit() {
      return this.limitLabel || fileSize(this.maxFileSize);
    },
    conditions() {
      const formats = this.formats ? this.formats + " " : "";
      return this.multiple
        ? `${formats}파일당 최대 ${this.limit}  ·  한 번에 ${this.maxFiles}개까지`
        : `${formats}파일 1개  ·  최대 ${this.limit}`;
    },
  },
  methods: {
    activate(scope) {
      if (scope.canUpload) scope.upload();
      else if (scope.canAddFiles) scope.pickFiles();
      else scope.removeUploadedFiles();
    },
    uploadUrl() {
      return this.url.startsWith("/") ? (window.path_prefix || "") + this.url : this.url;
    },
    added(files) {
      this.selection = files.length === 1 ? files[0].name : `파일 ${files.length}개`;
      this.summary = this.selection + "  ·  " + fileSize(files.reduce((sum, file) => sum + file.size, 0));
      this.notice = { title: this.selection, hint: "선택한 파일 업로드" };
    },
    async rejected(files) {
      // Quasar는 일부 파일만 거부하면 같은 턴에 나머지 파일의 added도 보낸다.
      await this.$nextTick();
      const reason = files[0].failedPropValidation;
      if (reason === "accept") {
        this.showError("지원하지 않는 파일 형식입니다.", this.formatHint || `${this.formats} 파일을 선택하세요.`);
      } else if (reason === "max-file-size") {
        this.showError(`파일이 ${this.limit}를 초과했습니다.`, `${this.limit} 이하의 파일을 다시 선택하세요.`);
      } else if (reason === "max-files") {
        this.showError(`한 번에 ${this.maxFiles}개까지 첨부할 수 있습니다.`, "나머지 파일은 따로 선택하세요.");
      } else {
        this.showError("파일을 추가할 수 없습니다.", this.conditions);
      }
    },
    failed({ xhr }) {
      this.showError(xhr.status === 429 ? "다른 파일을 처리 중입니다." : "파일을 업로드하지 못했습니다.");
    },
    showError(title, hint = "파일을 확인한 뒤 다시 선택하세요.") {
      this.notice = { state: "error", title, hint };
      if (!this.$refs.qRef.isUploading) this.$refs.qRef.reset();
    },
    finish() {
      // 서버에서 처리 중 reset()을 호출해도 현재 요청을 중단하지 않는다.
      if (this.notice && this.notice.state !== "error") {
        this.notice = {
          state: "done",
          title: this.selection + (this.multiple ? " 첨부 완료" : " 선택 완료"),
          hint: this.successHint || (this.multiple ? this.conditions : "누르면 파일 선택을 해제합니다."),
        };
      }
      if (this.multiple || this.notice?.state !== "done") this.$refs.qRef.reset();
    },
    reset() {
      this.notice = null;
      if (!this.$refs.qRef.isUploading) this.$refs.qRef.reset();
    },
  },
};
