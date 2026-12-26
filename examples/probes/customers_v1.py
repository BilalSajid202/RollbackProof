"""Probes for the previous release. The module runs inside the sandbox with that release's code."""


def load():
    """Fill the original schema with synthetic rows, using the models of the previous release."""
    from shop.models import Customer, Invoice

    for index in range(100):
        customer = Customer.objects.create(full_name=f"Customer {index}", email=f"c{index}@example.invalid")
        Invoice.objects.create(customer=customer, amount_cents=100 + index, status="open")


def read(probe):
    from shop.models import Customer

    probe.equal(Customer.objects.get(email="c0@example.invalid").full_name, "Customer 0")


def insert(probe):
    from shop.models import Customer

    created = Customer.objects.create(full_name="Inserted", email="inserted@example.invalid")
    probe.equal(Customer.objects.get(pk=created.pk).full_name, "Inserted")


def work(probe):
    """Call the task function directly. Celery and django.tasks run in this process."""
    from shop.models import Invoice
    from shop.tasks import settle_invoices

    settle_invoices()
    probe.check(not Invoice.objects.filter(status="open").exists())
