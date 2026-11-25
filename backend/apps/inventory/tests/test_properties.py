"""Exit-criteria properties: the projection always equals the ledger, and layers always equal quantities."""

import threading
from decimal import Decimal

import pytest
from django.db import close_old_connections, transaction
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apps.core.exceptions import Conflict, ValidationFailure
from apps.inventory.models import StockQuant
from apps.inventory.services import ledger
from apps.inventory.services.ledger import Line
from apps.inventory.tests.conftest import issue, receive

D = Decimal

OP = st.tuples(st.sampled_from(["receipt", "issue", "transfer", "reverse"]), st.integers(0, 2), st.integers(0, 2),
               st.integers(0, 2), st.integers(1, 20), st.integers(1, 200), st.integers(0, 50))


@pytest.mark.django_db
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(ops=st.lists(OP, min_size=1, max_size=25))
def test_projection_equals_ledger_and_layers_equal_quantities_for_any_sequence(
        ops, move, boss, company, branch_a, branch_b, v1, v2, vneg, loc_a1, loc_a2, loc_b1):
    locs = [loc_a1, loc_a2, loc_b1]
    variants = [v1, v2, vneg]
    branches = {loc_a1.pk: branch_a, loc_a2.pk: branch_a, loc_b1.pk: branch_b}
    posted = []
    with transaction.atomic():  # every example starts from an empty ledger and is rolled back
        for kind, a, b, vi, qty, cost, pick in ops:
            loc, loc2, var = locs[a], locs[b], variants[vi]
            try:
                if kind == "receipt":
                    m = move([Line(variant_id=var.pk, quantity=D(qty), to_location_id=loc.pk, unit_cost=D(cost))],
                             move_type="receipt", branch=branches[loc.pk])
                elif kind == "issue":
                    m = move([Line(variant_id=var.pk, quantity=D(qty), from_location_id=loc.pk)], move_type="issue",
                             branch=branches[loc.pk])
                elif kind == "transfer" and loc.pk != loc2.pk:
                    m = move([Line(variant_id=var.pk, quantity=D(qty), from_location_id=loc.pk, to_location_id=loc2.pk)],
                             move_type="transfer", branch=branches[loc.pk])
                elif kind == "reverse" and posted:
                    ledger.reverse_move(actor=boss, move=posted[pick % len(posted)], reason="prop")
                    continue
                else:
                    continue
                posted.append(m)
            except (Conflict, ValidationFailure):
                pass  # refused operations must leave no trace: the invariants below prove it
            assert ledger.verify_projection(company.pk) == []
            for q in StockQuant.objects.unscoped().filter(company=company).exclude(variant=vneg):
                assert q.quantity >= 0
        transaction.set_rollback(True)


@pytest.mark.django_db(transaction=True)
def test_concurrent_issues_cannot_oversell(move, v1, loc_a1, company, boss, branch_a):
    receive(move, v1, loc_a1, 15, "10")
    results, barrier = [], threading.Barrier(2)

    def go():
        close_old_connections()
        try:
            barrier.wait()
            issue(move, v1, loc_a1, 10)
            results.append("ok")
        except Conflict as e:
            results.append(e.code)
        finally:
            close_old_connections()

    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sorted(results) == ["insufficient_stock", "ok"], results
    assert StockQuant.objects.unscoped().get(location=loc_a1, variant=v1).quantity == 5
    assert ledger.verify_projection(company.pk) == []


@pytest.mark.django_db(transaction=True)
def test_concurrent_replays_of_one_document_post_once(move, v1, loc_a1, company, boss):
    receive(move, v1, loc_a1, 20, "10")
    ids, barrier = [], threading.Barrier(4)

    def go():
        close_old_connections()
        try:
            barrier.wait()
            m = issue(move, v1, loc_a1, 2, source_type="sale", source_id="RACE-1")
            ids.append(m.pk)
        finally:
            close_old_connections()

    ts = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ids) == 4 and len(set(ids)) == 1
    assert StockQuant.objects.unscoped().get(location=loc_a1, variant=v1).quantity == 18
    assert ledger.verify_projection(company.pk) == []
