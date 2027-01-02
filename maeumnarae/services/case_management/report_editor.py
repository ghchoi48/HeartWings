"""한 사례·문서 종류의 편집 상태. 전환과 미리보기에는 쓰기 작업이 없다."""

from typing import Literal

from maeumnarae.core.case_models import CaseReportInput, ReportData, ReportKind, ReportReview
from maeumnarae.core.report_forms import FormData, ReportForm
from maeumnarae.core.rich_text import clean_html
from maeumnarae.repositories.journals.case_report_repo import CaseReportRepository
from maeumnarae.services.case_management.report_render import render_html

Mode = Literal['legacy_html', 'structured', 'preview']
SEPARATE_SOURCES = '자유서식과 항목별 서식은 자동 변환되지 않습니다. 각 서식에서 따로 저장해 주세요.'


class ReportEditor:
    """저장할 때 현재 형식의 입력과 열 때의 수정 번호를 기존 저장소에 전달한다."""

    def __init__(self, reports: CaseReportRepository | None, kind: ReportKind, *,
                 form: ReportForm | None = None, linked: dict[str, str] | None = None):
        if reports:
            self.legacy, self.original, self.draft_count, self.notice = reports.editor_snapshot(kind)
        else:
            self.legacy = CaseReportInput(kind=kind, format='legacy_html', html='')
            self.original, self.draft_count, self.notice = None, 0, ''
        self._initial_html = clean_html(self.legacy.html)
        self._html = self._initial_html
        self._source = 'legacy_html'
        self.mode: Mode = 'legacy_html'
        self.reviews = {'legacy_html': self.legacy.review, 'structured': self.saved_review('structured')}
        self.data = None
        if self.notice:
            return

        if self.original:
            self.data = self.original.data
        elif form:
            if form.kind != kind:
                raise ValueError('보고서 종류에 맞는 서식을 선택하세요.')
            self.data = FormData.new(form, linked=linked)

    @property
    def source(self):
        return self._source

    def saved_review(self, source):
        report = self.legacy if source == 'legacy_html' else self.original
        return report.review if report else ReportReview(version=1)

    @property
    def review(self):
        return self.reviews[self.source]

    @review.setter
    def review(self, value):
        # 임시저장용 얕은 사본과 변경 가능한 사전을 공유하지 않는다.
        self.reviews = {**self.reviews, self.source: value}

    def set_work_state(self, state):
        if state == 'complete' and self.source == 'structured' and self.data.missing():
            raise ValueError('필수 항목을 입력한 뒤 작성 완료를 선택하세요.')
        self.review = ReportReview(version=1, state=state, marks=self.review.marks)

    def recheck(self):
        if self.review.state == 'complete':
            self.set_work_state('review')

    def saved(self, report):
        """이전에 캡처한 원본만 갱신한다. 다른 형식과 저장 중 추가 입력은 유지한다."""
        if report.format == 'legacy_html':
            self.legacy = report
            self._initial_html = clean_html(report.html)
        else:
            self.original = report

    @property
    def html(self):
        """편집기에는 정제한 표시본만 전달한다."""
        return self._html

    @property
    def revision(self):
        return self.revision_for(self._source)

    def revision_for(self, source):
        if source == 'legacy_html':
            return getattr(self.legacy, 'revision', 1)
        return self.original.revision if self.original else 0

    def switch(self, mode: Mode) -> str:
        if mode not in ('legacy_html', 'structured', 'preview'):
            raise ValueError('지원하지 않는 작성 모드입니다.')
        if mode == 'structured' and self.data is None:
            raise ValueError(self.notice or '사용할 수 있는 항목별 서식이 없습니다.')
        if mode != 'preview' and mode != self._source:
            self.notice = SEPARATE_SOURCES
            if mode == 'structured' and isinstance(self.data, ReportData):
                self.notice += ' 이전 항목별 서식은 읽기 전용입니다.'
            self._source = mode
        self.mode = mode
        return self.notice

    def set_html(self, html: str):
        if self.mode != 'legacy_html':
            raise ValueError('자유서식 작성 모드에서만 편집할 수 있습니다.')
        if html == self._html:
            return
        cleaned = self._initial_html if html == self._initial_html else clean_html(html)
        value = CaseReportInput(kind=self.legacy.kind, format='legacy_html', html=cleaned).html
        if value != self._html:
            self.recheck()
            self._html = value

    def update(self, changes):
        if self.mode != 'structured' or not isinstance(self.data, FormData):
            raise ValueError('이 모드 또는 서식에서는 항목을 편집할 수 없습니다.')
        if not changes:
            return
        updated = self.data.updated(changes)
        if updated.values != self.data.values:
            self.recheck()
        self.data = updated

    def preview(self, *, show_empty=False):
        return render_html(self.html if self._source == 'legacy_html' else self.data, show_empty=show_empty)

    def for_save(self) -> CaseReportInput:
        if self.mode == 'preview':
            raise ValueError('작성 모드에서 저장하세요.')
        if self.mode == 'legacy_html':
            html = self.legacy.html if self._html == self._initial_html else self._html
            return CaseReportInput(kind=self.legacy.kind, format='legacy_html', html=html, review=self.review)
        if not isinstance(self.data, FormData):
            raise ValueError('입력 유형을 확인할 수 없는 이전 항목별 서식은 읽기 전용입니다.')
        return CaseReportInput.from_form(self.data, review=self.review)
