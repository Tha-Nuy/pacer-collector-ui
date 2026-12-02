from django.contrib import admin

from .models import (
    CaseDocument,
    DownloadRecord,
    MdlDocument,
    MdlMatter,
    MdlMemberCase,
    OpenedCase,
    Receipt,
)


class DownloadRecordInline(admin.TabularInline):
    model = DownloadRecord
    extra = 0
    fields = ("timestamp", "entry_no", "short_description", "filename", "cost", "source")


class CaseDocumentInline(admin.TabularInline):
    model = CaseDocument
    extra = 0
    fields = ("pick_key", "entry_no", "short_description", "source", "available", "estimated_cost")


@admin.register(OpenedCase)
class OpenedCaseAdmin(admin.ModelAdmin):
    list_display = ("case_key", "title", "last_source", "last_opened", "docs_downloaded_count")
    inlines = [CaseDocumentInline, DownloadRecordInline]


@admin.register(Receipt)
class ReceiptAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "label", "amount", "kind", "case_key")


class MdlMemberInline(admin.TabularInline):
    model = MdlMemberCase
    extra = 0
    fields = ("court_id", "docket", "title", "active", "has_docs")


@admin.register(MdlMatter)
class MdlMatterAdmin(admin.ModelAdmin):
    list_display = ("key", "name", "mdl_number", "lead_docket", "status")
    inlines = [MdlMemberInline]


@admin.register(MdlDocument)
class MdlDocumentAdmin(admin.ModelAdmin):
    list_display = ("member", "entry_no", "doc_type", "status", "source")
