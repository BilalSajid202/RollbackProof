"""Probes of the candidate that renames full_name to name."""


def write_new_rows():
    from shop.models import Customer, Invoice

    customer = Customer.objects.create(name="New customer", email="new@example.invalid")
    Invoice.objects.create(customer=customer, number="B-1", amount_cents=5)


def read(probe):
    from shop.models import Customer

    probe.equal(Customer.objects.get(email="c0@example.invalid").name, "Customer 0")


def insert(probe):
    from shop.models import Customer

    created = Customer.objects.create(name="Inserted", email="inserted@example.invalid")
    probe.equal(Customer.objects.get(pk=created.pk).name, "Inserted")
