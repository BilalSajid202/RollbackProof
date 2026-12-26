"""Probes for Healthchecks that go through its own views, models and worker."""

HOST = {"HTTP_HOST": "localhost:8000"}
BODY = b"backup finished, " * 10


def load():
    from datetime import timedelta

    from django.contrib.auth.models import User
    from django.utils.timezone import now
    from hc.accounts.models import Profile, Project
    from hc.api.models import Channel, Check, Ping

    for name in ("alice", "bob"):
        user = User(username=name, email=f"{name}@example.org")
        user.set_password("password")
        user.save()
        Profile.objects.for_user(user)
        project = Project.objects.create(owner=user, name=f"{name} project", badge_key=name)
        channel = Channel.objects.create(project=project, kind="email", value=user.email, email_verified=True)
        for index in range(10):
            check = Check.objects.create(project=project, name=f"{name} check {index}", slug=f"{name}-{index}")
            channel.checks.add(check)
            for _ in range(5):
                check.ping("192.0.2.1", "http", "post", "curl", BODY, "success", None)
    # Overdue, so the alert worker has something to do.
    late = Check.objects.get(name="bob check 9")
    Check.objects.filter(pk=late.pk).update(last_ping=now() - timedelta(days=9), alert_after=now() - timedelta(days=7))
    if any(field.name == "body" for field in Ping._meta.get_fields()):
        first = Ping.objects.filter(owner__name="alice check 0").order_by("n").first()
        Ping.objects.filter(pk=first.pk).update(body="stored as text", body_raw=None)


def write_new_rows():
    """Write the values that only the newer releases can store."""
    from django.contrib.auth.models import User
    from hc.accounts.models import Profile, Project
    from hc.accounts.views import _make_user
    from hc.api.models import Check, Flip

    user = _make_user("carol@example.org", "Europe/Riga")
    profile = Profile.objects.get(user=user)
    names = {field.name for model in (Check, Profile) for field in model._meta.get_fields()}
    if "daily" in dict(Profile._meta.get_field("reports").choices):
        profile.reports = "daily"
    if "totp_last_timecode" in names:
        profile.totp_last_timecode = 59_000_000
    profile.save()
    check = Check(project=Project.objects.get(owner=user), name="carol check")
    if "filter_http_body" in names:
        check.filter_http_body = check.filter_default_fail = True
    check.save()
    check.ping("192.0.2.1", "http", "post", "curl", BODY, "fail", None)
    if Flip._meta.pk.get_internal_type() == "BigAutoField":
        Flip.objects.create(id=2**31 + 5, owner=check, created=check.created, old_status="up", new_status="down")
    alice = User.objects.get(username="alice")
    Check.objects.get(project__owner=alice, name="alice check 1").ping("192.0.2.1", "http", "post", "curl", b"new", "success", None)


def _client(username=None):
    from django.contrib.auth.models import User
    from django.test import Client

    client = Client(**HOST)
    if username:
        client.force_login(User.objects.get(username=username), backend="hc.accounts.backends.EmailBackend")
    return client


def ping(probe):
    """A monitored job reports in: the most important request of the service."""
    from hc.api.models import Check, Ping

    check = Check.objects.get(name="alice check 2")
    response = _client().post(f"/ping/{check.code}", data=BODY, content_type="text/plain")
    probe.equal(response.status_code, 200)
    stored = Ping.objects.filter(owner=check).order_by("-n").first()
    probe.equal((stored.n, bytes(stored.body_raw)), (6, BODY))


def dashboard(probe):
    from hc.accounts.models import Project

    project = Project.objects.get(name="alice project")
    response = _client("alice").get(f"/projects/{project.code}/checks/")
    probe.equal(response.status_code, 200)
    probe.check(b"alice check 3" in response.content)


def history(probe):
    """The oldest ping still shows its body."""
    from hc.api.models import Check, Ping

    check = Check.objects.get(name="alice check 0")
    client = _client("alice")
    probe.equal(client.get(f"/checks/{check.code}/details/").status_code, 200)
    oldest = Ping.objects.filter(owner=check).order_by("n").first()
    probe.check(oldest.get_body() in ("stored as text", BODY.decode()))
    response = client.get(f"/checks/{check.code}/pings/{oldest.n}/")
    probe.equal(response.status_code, 200)
    probe.check(oldest.get_body().encode() in response.content)


def signup(probe):
    from django.contrib.auth.models import User

    client = _client()
    response = client.post("/accounts/signup/", {"identity": "dave@example.org", "tz": "Europe/Riga"})
    probe.equal(response.status_code, 200)
    user = User.objects.get(email="dave@example.org")
    probe.equal((user.profile.tz, user.project_set.count()), ("Europe/Riga", 1))


def create_check(probe):
    from hc.accounts.models import Project
    from hc.api.models import Check

    project = Project.objects.get(name="alice project")
    values = {"name": "nightly", "slug": "nightly", "tags": "", "kind": "simple", "timeout": "120", "grace": "60", "tz": "UTC",
              "schedule": "* * * * *"}
    response = _client("alice").post(f"/projects/{project.code}/checks/add/", values)
    probe.equal(response.status_code, 302)
    probe.equal(Check.objects.get(name="nightly").timeout.total_seconds(), 120)


def alerts(probe):
    """The background worker marks an overdue check as down."""
    from hc.api.management.commands.sendalerts import Command
    from hc.api.models import Check, Flip

    worker = Command()
    while worker.handle_going_down():
        pass
    late = Check.objects.get(name="bob check 9")
    probe.equal(late.status, "down")
    probe.check(Flip.objects.filter(owner=late, new_status="down", processed=None).exists())
