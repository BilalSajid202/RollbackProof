"""Candidate fixture that writes a status the previous worker does not know."""


def write_new_rows():
    from shop.models import Customer, Invoice

    customer = Customer.objects.create(full_name="New customer", email="new@example.invalid")
    Invoice.objects.create(customer=customer, number="B-1", amount_cents=5, status="disputed")
