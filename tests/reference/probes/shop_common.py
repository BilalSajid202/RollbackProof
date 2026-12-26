"""Probes that use only fields both releases share."""


def load():
    from shop.models import Customer, Invoice

    for index in range(50):
        customer = Customer.objects.create(full_name=f"Customer {index}", email=f"c{index}@example.invalid")
        Invoice.objects.create(customer=customer, number=f"A-{index}", amount_cents=100 + index,
                               status=("draft", "sent", "paid")[index % 3])


def write_new_rows():
    from shop.models import Customer, Invoice

    customer = Customer.objects.create(full_name="New customer", email="new@example.invalid")
    Invoice.objects.create(customer=customer, number="B-1", amount_cents=5)


def read(probe):
    from shop.models import Customer

    customer = Customer.objects.get(email="c0@example.invalid")
    probe.equal(customer.full_name, "Customer 0")
    probe.check(Customer.objects.count() >= 50)


def insert(probe):
    from shop.models import Customer

    created = Customer.objects.create(full_name="Inserted", email="inserted@example.invalid")
    probe.equal(Customer.objects.get(pk=created.pk).full_name, "Inserted")


def work(probe):
    from shop.models import Invoice
    from shop.worker import advance_invoices

    probe.equal(advance_invoices(), Invoice.objects.count())
    probe.equal(Invoice.objects.filter(status="draft").count(), 0)
