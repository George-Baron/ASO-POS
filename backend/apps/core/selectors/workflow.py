from apps.core.models import StatusHistory


def history_for(user, doc_type: str, doc_id):
    """Status history of one document, limited to what ``user`` may see."""
    return StatusHistory.objects.for_user(user).filter(doc_type=doc_type, doc_id=str(doc_id))
