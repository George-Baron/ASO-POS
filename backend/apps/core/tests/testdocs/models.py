from django.db import models

from apps.core.models import WorkflowDocument


class SampleDoc(WorkflowDocument):
    """Test-only document (table created by syncdb, no migration)."""

    WORKFLOW_TYPE = "sample_doc"
    title = models.CharField(max_length=50, default="x")
