from .models import Invoice

NEXT = {"draft": "sent", "sent": "paid", "paid": "paid", "disputed": "sent"}


def advance_invoices():
    """Move every invoice one step. An unknown status is a defect, so it raises."""
    count = 0
    for invoice in Invoice.objects.order_by("id"):
        invoice.status = NEXT[invoice.status]
        invoice.save(update_fields=["status"])
        count += 1
    return count
