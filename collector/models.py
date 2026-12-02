from django.db import models


class OpenedCase(models.Model):
    case_key = models.CharField(max_length=120, unique=True)
    court_id = models.CharField(max_length=20)
    docket = models.CharField(max_length=60)
    title = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=20, blank=True)
    nature_of_suit = models.CharField(max_length=20, blank=True)
    filed = models.CharField(max_length=30, blank=True)
    terminated = models.CharField(max_length=30, blank=True)
    case_id = models.CharField(max_length=40, blank=True)
    first_opened = models.DateTimeField(auto_now_add=True)
    last_opened = models.DateTimeField(auto_now=True)
    docs_downloaded_count = models.IntegerField(default=0)
    last_source = models.CharField(max_length=20, blank=True)
    cached_run = models.JSONField(default=dict, blank=True)
    parties_json = models.JSONField(default=list, blank=True)
    parties_fetched_at = models.DateTimeField(null=True, blank=True)
    entries_json = models.JSONField(default=list, blank=True)
    entries_fetched_at = models.DateTimeField(null=True, blank=True)
    entries_source = models.CharField(max_length=20, blank=True)
    associated_json = models.JSONField(default=dict, blank=True)
    associated_fetched_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-last_opened"]

    def __str__(self):
        return self.case_key


class CaseLink(models.Model):
    """SQL projection of graph case↔case relationships."""

    source_key = models.CharField(max_length=160)
    target_key = models.CharField(max_length=160)
    kind = models.CharField(max_length=40)
    relation = models.CharField(max_length=40)
    directed = models.BooleanField(default=True)
    start_date = models.CharField(max_length=30, blank=True)
    end_date = models.CharField(max_length=30, blank=True)
    title = models.CharField(max_length=300, blank=True)
    target_docket = models.CharField(max_length=80, blank=True)
    target_court_id = models.CharField(max_length=40, blank=True)
    pacer_case_id = models.CharField(max_length=40, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    observations = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["source_key", "kind", "target_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["source_key", "target_key", "kind", "relation"],
                name="uniq_cmecf_case_link",
            ),
        ]

    def __str__(self):
        return f"{self.source_key} · {self.kind} · {self.target_key}"


class CaseDocument(models.Model):
    case = models.ForeignKey(OpenedCase, on_delete=models.CASCADE, related_name="documents")
    pick_key = models.CharField(max_length=80)
    entry_no = models.CharField(max_length=20, blank=True)
    attachment_no = models.CharField(max_length=20, blank=True)
    date = models.CharField(max_length=30, blank=True)
    short_description = models.TextField(blank=True)
    full_description = models.TextField(blank=True)
    doc_type = models.CharField(max_length=40, blank=True)
    source = models.CharField(max_length=20, blank=True)
    available = models.BooleanField(default=False)
    pacer_doc_id = models.CharField(max_length=40, blank=True)
    pacer_seq_no = models.CharField(max_length=40, blank=True)
    cl_rd_id = models.IntegerField(null=True, blank=True)
    downloaded_path = models.CharField(max_length=500, blank=True)
    docket_pages = models.IntegerField(null=True, blank=True)
    estimated_pages = models.IntegerField(null=True, blank=True)
    estimated_cost = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    cost_estimated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["entry_no", "attachment_no", "pick_key"]
        constraints = [
            models.UniqueConstraint(fields=["case", "pick_key"], name="uniq_case_document_pick_key"),
        ]

    def __str__(self):
        return f"{self.case.case_key} · {self.pick_key}"


class Receipt(models.Model):
    KIND_CHOICES = [
        ("pcl_search", "PCL search"),
        ("docket", "Docket report"),
        ("associated_cases", "Associated cases"),
        ("document", "Document"),
        ("courtlistener", "CourtListener"),
    ]
    timestamp = models.DateTimeField(auto_now_add=True)
    case_key = models.CharField(max_length=120, null=True, blank=True)
    label = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=8, decimal_places=2)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.label} ${self.amount}"


class DownloadRecord(models.Model):
    case = models.ForeignKey(OpenedCase, on_delete=models.CASCADE, related_name="downloads")
    timestamp = models.DateTimeField(auto_now_add=True)
    pick_key = models.CharField(max_length=80, blank=True)
    entry_no = models.CharField(max_length=20, blank=True)
    short_description = models.TextField(blank=True)
    filename = models.CharField(max_length=200, blank=True)
    filepath = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, blank=True)
    pages = models.IntegerField(default=0)
    cost = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    receipt = models.ForeignKey(Receipt, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self):
        return f"{self.case.case_key} · {self.filename or self.pick_key}"


class BatchJob(models.Model):
    """Background bulk Entries/Fetch job (github single-user)."""

    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("running", "Running"),
        ("done", "Done"),
        ("failed", "Failed"),
        ("canceled", "Canceled"),
    ]

    id = models.UUIDField(primary_key=True, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="queued")
    source_name = models.CharField(max_length=200, blank=True)
    policy = models.JSONField(default=dict, blank=True)
    rows = models.JSONField(default=list, blank=True)
    error_queue = models.JSONField(default=list, blank=True)
    total_count = models.IntegerField(default=0)
    done_count = models.IntegerField(default=0)
    error_count = models.IntegerField(default=0)
    current_label = models.CharField(max_length=300, blank=True)
    message = models.CharField(max_length=500, blank=True)
    cancel_requested = models.BooleanField(default=False)
    log_lines = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"BatchJob {self.id} · {self.status}"

    @property
    def progress_pct(self) -> int:
        if self.total_count <= 0:
            return 0
        return min(100, int(100 * self.done_count / self.total_count))


class MdlMatter(models.Model):
    """One multidistrict litigation. Independent of collector inventory."""

    key = models.CharField(max_length=80, unique=True)
    name = models.CharField(max_length=300)
    court_id = models.CharField(max_length=20, blank=True)
    lead_docket = models.CharField(max_length=60, blank=True)
    mdl_number = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=20, default="open")
    progress_pct = models.IntegerField(default=0)
    last_discovery_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name or self.key


class MdlMemberCase(models.Model):
    matter = models.ForeignKey(MdlMatter, on_delete=models.CASCADE, related_name="members")
    court_id = models.CharField(max_length=20)
    docket = models.CharField(max_length=60)
    title = models.CharField(max_length=300, blank=True)
    pacer_case_id = models.CharField(max_length=40, blank=True)
    case_link = models.CharField(max_length=400, blank=True)
    filed = models.CharField(max_length=30, blank=True)
    closed = models.CharField(max_length=30, blank=True)
    nature_of_suit = models.CharField(max_length=80, blank=True)
    sources = models.JSONField(default=list, blank=True)
    courts = models.JSONField(default=list, blank=True)
    lawyers = models.JSONField(default=list, blank=True)
    active = models.BooleanField(default=True)
    has_docs = models.BooleanField(default=False)
    prior_analysis = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["docket"]
        constraints = [
            models.UniqueConstraint(
                fields=["matter", "docket"],
                name="uniq_mdl_member_docket",
            ),
        ]

    def __str__(self):
        return f"{self.court_id}|{self.docket}"


class MdlDocument(models.Model):
    member = models.ForeignKey(
        MdlMemberCase, on_delete=models.CASCADE, related_name="documents"
    )
    entry_no = models.CharField(max_length=20, blank=True)
    description = models.TextField(blank=True)
    doc_type = models.CharField(max_length=80, blank=True)
    source = models.CharField(max_length=20, blank=True)
    path = models.CharField(max_length=500, blank=True)
    status = models.CharField(max_length=30, default="planned")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["entry_no", "id"]
