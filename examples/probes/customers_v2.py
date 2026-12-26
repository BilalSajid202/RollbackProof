"""Probes for the candidate release."""


def write_new_rows():
    """Write every new kind of value the candidate can store. The rollback cell reads these rows with old code."""
    from shop.models import Customer, Invoice

    customer = Customer.objects.create(name="New customer", email="new@example.invalid")
    Invoice.objects.create(customer=customer, amount_cents=500, status="disputed")


def read(probe):
    from shop.models import Customer

    probe.equal(Customer.objects.get(email="c0@example.invalid").name, "Customer 0")


def insert(probe):
    from shop.models import Customer

    created = Customer.objects.create(name="Inserted", email="inserted@example.invalid")
    probe.equal(Customer.objects.get(pk=created.pk).name, "Inserted")


def work(probe):
    from shop.models import Invoice
    from shop.tasks import settle_invoices

    settle_invoices()
    probe.check(not Invoice.objects.filter(status="open").exists())
