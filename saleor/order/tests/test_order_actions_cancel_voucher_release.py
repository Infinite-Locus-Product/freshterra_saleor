"""FRES-2629 B04: a whole-order cancel gives the voucher use back.

ERP cancels the Sales Order, our backend calls ``orderCancel``, and the customer must be
able to use the coupon again: the code's ``used`` count drops, a single-use code is
active again and the once-per-customer record is removed. Only orders whose checkout
counted the usage release it.
"""

import pytest

from ...discount.models import VoucherCustomer
from ...plugins.manager import get_plugins_manager
from .. import OrderOrigin, OrderStatus
from ..actions import cancel_order


def _order_with_used_voucher(
    order, voucher, *, origin=OrderOrigin.CHECKOUT, single_use=False
):
    voucher.usage_limit = 5
    voucher.apply_once_per_customer = True
    voucher.single_use = single_use
    voucher.save(update_fields=["usage_limit", "apply_once_per_customer", "single_use"])
    code = voucher.codes.first()
    code.used = 1
    code.is_active = not single_use
    code.save(update_fields=["used", "is_active"])
    VoucherCustomer.objects.create(
        voucher_code=code, customer_email=order.get_customer_email()
    )
    order.voucher = voucher
    order.voucher_code = code.code
    order.origin = origin
    order.save(update_fields=["voucher", "voucher_code", "origin"])
    return code


def _cancel(order):
    cancel_order(order, None, None, get_plugins_manager(allow_replica=False))


def test_cancel_order_releases_voucher_usage(order_with_lines, voucher):
    code = _order_with_used_voucher(order_with_lines, voucher)

    _cancel(order_with_lines)

    code.refresh_from_db()
    assert order_with_lines.status == OrderStatus.CANCELED
    assert code.used == 0
    assert not VoucherCustomer.objects.filter(voucher_code=code).exists()


def test_cancel_order_reactivates_single_use_code(order_with_lines, voucher):
    code = _order_with_used_voucher(order_with_lines, voucher, single_use=True)

    _cancel(order_with_lines)

    code.refresh_from_db()
    assert code.is_active is True


def test_cancel_draft_origin_order_keeps_usage_when_drafts_are_not_counted(
    order_with_lines, voucher
):
    order_with_lines.channel.include_draft_order_in_voucher_usage = False
    order_with_lines.channel.save(
        update_fields=["include_draft_order_in_voucher_usage"]
    )
    code = _order_with_used_voucher(order_with_lines, voucher, origin=OrderOrigin.DRAFT)

    _cancel(order_with_lines)

    code.refresh_from_db()
    assert code.used == 1
    assert VoucherCustomer.objects.filter(voucher_code=code).exists()


def test_cancel_draft_origin_order_releases_when_drafts_are_counted(
    order_with_lines, voucher
):
    order_with_lines.channel.include_draft_order_in_voucher_usage = True
    order_with_lines.channel.save(
        update_fields=["include_draft_order_in_voucher_usage"]
    )
    code = _order_with_used_voucher(order_with_lines, voucher, origin=OrderOrigin.DRAFT)

    _cancel(order_with_lines)

    code.refresh_from_db()
    assert code.used == 0


@pytest.mark.parametrize("voucher_code", [None, "NO-SUCH-CODE"])
def test_cancel_order_without_a_known_voucher_code(order_with_lines, voucher_code):
    order_with_lines.voucher_code = voucher_code
    order_with_lines.save(update_fields=["voucher_code"])

    _cancel(order_with_lines)

    assert order_with_lines.status == OrderStatus.CANCELED


def test_cancel_order_twice_releases_the_use_once(order_with_lines, voucher):
    # C4: ERP's SO on_cancel and DN cancelled webhooks can both reach orderCancel.
    code = _order_with_used_voucher(order_with_lines, voucher)
    code.used = 2
    code.save(update_fields=["used"])

    _cancel(order_with_lines)
    _cancel(order_with_lines)

    code.refresh_from_db()
    assert code.used == 1


def test_cancel_draft_order_reactivates_single_use_code_even_when_drafts_not_counted(
    order_with_lines, voucher
):
    # C5: draft completion always deactivates a single-use code.
    order_with_lines.channel.include_draft_order_in_voucher_usage = False
    order_with_lines.channel.save(
        update_fields=["include_draft_order_in_voucher_usage"]
    )
    code = _order_with_used_voucher(
        order_with_lines, voucher, origin=OrderOrigin.DRAFT, single_use=True
    )

    _cancel(order_with_lines)

    code.refresh_from_db()
    assert code.is_active is True
    assert code.used == 1
