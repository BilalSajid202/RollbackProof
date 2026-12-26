from django.db import models


class Customer(models.Model):
    full_name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    active = models.BooleanField(default=True)
    segment = models.CharField(max_length=20, null=True)


class Invoice(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE)
    number = models.CharField(max_length=20, unique=True)
    amount_cents = models.IntegerField()
    status = models.CharField(max_length=20, default="draft", db_index=True)
    note = models.TextField(blank=True, default="")
