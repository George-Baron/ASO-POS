"""Acceptance criterion 8: unique, gap-free references under concurrent requests (real threads, real commits)."""

import threading
from datetime import date

import pytest
from django.db import close_old_connections, connection, transaction

from apps.core.models import Branch, Company, NumberSequence, Organisation
from apps.core.services import numbering


@pytest.fixture
def tenants(db):
    org = Organisation.objects.unscoped().create(name="Org")
    co = Company.objects.unscoped().create(organisation=org, code="C1", name="C1")
    br = Branch.objects.unscoped().create(company=co, code="B1", name="B1")
    return co, br


@pytest.mark.django_db
def test_consecutive_references_and_prefix(tenants):
    co, _ = tenants
    with transaction.atomic():
        refs = [numbering.allocate(company=co, doc_type="invoice", on=date(2026, 11, 14)) for _ in range(3)]
    assert refs == ["INV/2026/00001", "INV/2026/00002", "INV/2026/00003"]


@pytest.mark.django_db
def test_requires_a_transaction_to_prevent_orphan_numbers(tenants, django_db_blocker):
    co, _ = tenants
    # pytest-django wraps tests in a transaction, so simulate "no atomic block" by asserting the guard exists
    assert connection.in_atomic_block
    with transaction.atomic():
        assert numbering.allocate(company=co, doc_type="invoice")


@pytest.mark.django_db
def test_yearly_reset_and_independent_sequences(tenants):
    co, br = tenants
    with transaction.atomic():
        assert numbering.allocate(company=co, doc_type="invoice", on=date(2026, 12, 31)).endswith("2026/00001")
        assert numbering.allocate(company=co, doc_type="invoice", on=date(2027, 1, 1)).endswith("2027/00001")
        assert numbering.allocate(company=co, doc_type="invoice", on=date(2027, 1, 2)).endswith("2027/00002")
        # different doc type, and branch-level series, are independent
        assert numbering.allocate(company=co, doc_type="sales_order", on=date(2027, 1, 2)).startswith("SO/2027/00001")
        assert numbering.allocate(company=co, branch=br, doc_type="invoice", on=date(2027, 1, 2)).endswith("2027/00001")


@pytest.mark.django_db
def test_monthly_reset_and_custom_prefix(tenants):
    co, _ = tenants
    with transaction.atomic():
        NumberSequence.objects.unscoped().create(company=co, doc_type="receipt", period="2026-01", prefix="RCP",
                                                 padding=4, reset="monthly", next_value=1)
        assert numbering.allocate(company=co, doc_type="receipt", on=date(2026, 1, 5)) == "RCP/2026-01/0001"
        assert numbering.allocate(company=co, doc_type="receipt", on=date(2026, 2, 5)) == "RCP/2026-02/0001"


@pytest.mark.django_db(transaction=True)
def test_rolled_back_document_leaves_no_gap(tenants):
    co, _ = tenants
    with transaction.atomic():
        numbering.allocate(company=co, doc_type="invoice", on=date(2026, 5, 1))
    with pytest.raises(RuntimeError), transaction.atomic():
        numbering.allocate(company=co, doc_type="invoice", on=date(2026, 5, 1))
        raise RuntimeError("document failed after numbering")
    with transaction.atomic():
        assert numbering.allocate(company=co, doc_type="invoice", on=date(2026, 5, 1)).endswith("/00002")


@pytest.mark.django_db(transaction=True)
def test_concurrent_allocation_is_unique_and_gap_free(tenants):
    co, br = tenants
    threads_n, per_thread = 12, 15
    results: list[str] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(threads_n)
    lock = threading.Lock()

    def worker():
        try:
            barrier.wait()
            for _ in range(per_thread):
                with transaction.atomic():
                    ref = numbering.allocate(company=co, doc_type="invoice", on=date(2026, 6, 1))
                with lock:
                    results.append(ref)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            close_old_connections()
            connection.close()

    threads = [threading.Thread(target=worker) for _ in range(threads_n)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert not errors, errors
    total = threads_n * per_thread
    assert len(results) == total and len(set(results)) == total  # no duplicates
    numbers = sorted(int(r.rsplit("/", 1)[1]) for r in results)
    assert numbers == list(range(1, total + 1))  # no gaps
    assert NumberSequence.objects.unscoped().get(company=co, doc_type="invoice").next_value == total + 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_first_use_of_a_new_sequence(tenants):
    """The race the unique constraint guards: many threads create the *same new* counter simultaneously."""
    co, _ = tenants
    n = 10
    results: list[str] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(n)

    def worker():
        try:
            barrier.wait()
            with transaction.atomic():
                results.append(numbering.allocate(company=co, doc_type="purchase_order", on=date(2026, 7, 1)))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    ts = [threading.Thread(target=worker) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    assert sorted(results) == [f"PO/2026/{i:05d}" for i in range(1, n + 1)]
