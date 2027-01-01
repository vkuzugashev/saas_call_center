import os
import sys
from types import SimpleNamespace
from jinja2 import Environment, FileSystemLoader

TPL = r"C:\workspace\saas_call_center\services\app\templates"
env = Environment(loader=FileSystemLoader(TPL), autoescape=False)
env.filters["hb"] = lambda v: str(v) if v is not None else ""
env.globals["hb"] = lambda v: str(v) if v is not None else ""
env.globals["url_for"] = lambda *a, **k: "#"
env.globals["panel_for"] = lambda *a, **k: "#"
env.globals["get_flashed_messages"] = lambda *a, **k: []
env.globals["request"] = SimpleNamespace(args=SimpleNamespace(get=lambda *a, **k: None))
env.globals["current_user"] = SimpleNamespace(is_authenticated=True, is_anonymous=False, is_platform_admin=True,
                                              is_admin=True, is_super_admin=False, email="a@b.c", tenant_id="demo",
                                              has_role=lambda r: False, id=1)


def tenant(**kw):
    base = dict(name="Demo", id="demo", plan="pro", status="active", created_at="2027-01-01",
                max_extensions=5, max_trunks=1, monthly_call_limit=100)
    base.update(kw)
    return SimpleNamespace(**base)


def row(n=3):
    return tuple(("v%d" % i) for i in range(n))


def trow():
    return SimpleNamespace(id=1, name="t1", plan="free", status="active", created_at="2027-01-01",
                           users_n=0, exten_n=0, contacts_n=0, did_n=0, trunks_n=0, queues_n=0,
                           calls_month=0, last_call="—", reg_ok=0, reg_total=0)


admin_dir = os.path.join(TPL, "admin")
files = []
for root, _d, fs in os.walk(admin_dir):
    for f in fs:
        if f.endswith(".html"):
            files.append(os.path.relpath(os.path.join(root, f), TPL).replace("\\", "/"))

ctx = {
    "admin/admin.html": dict(platform_admin=True, rows=[trow()], total=1, q=""),
    "admin/tenant.html": dict(tenant=tenant()),
    "admin/tenant_users.html": dict(tenant=tenant(), rows=[row(5)]),
    "admin/tenant_exten.html": dict(tenant=tenant(), rows=[row(5)]),
    "admin/tenant_contacts.html": dict(tenant=tenant(), rows=[row(4)]),
    "admin/tenant_dids.html": dict(tenant=tenant(), rows=[row(2)], trunks=[]),
    "admin/tenant_trunks.html": dict(tenant=tenant(), rows=[], scope="tenant", edit_row=None),
    "admin/tenant_queue.html": dict(tenant=tenant(), rows=[row(3)], edit=None, new=False, members=None, free_extens=None),
    "admin/tenant_regs.html": dict(tenant=tenant(), rows=[row(4)]),
    "admin/tenant_realtime.html": dict(tenant=tenant(), rows=[row(5)]),
    "admin/tenant_calls.html": dict(tenant=tenant(), rows=[row(5)]),
    "admin/audit.html": dict(audit_rows=[]),
    "admin/stats.html": dict(db_size="12 MB", db_bytes=12345678,
                             calls={"d1": [], "d7": [], "d30": []}, max_calls=0,
                             tables=[], rec={"total_bytes": 0, "path": "n/a", "tenants": []}),
    "admin/trunks/trunks.html": dict(tenant=tenant()),
    "contacts/contacts.html": dict(platform_admin=True, tid_scope="demo", types=["lead","contact","counterparty"],
                                   contacts=[], extensions=[], search="", contact_type=""),
    "contacts/edit_contact.html": dict(platform_admin=True, tid_scope="demo", types=["lead","contact","counterparty"],
                                       contact=SimpleNamespace(name="C", phone="7", source="manual", contact_type="contact", email="c@b.c", tags="", id=1)),
    "contacts/delete_contact.html": dict(platform_admin=True, tid_scope="demo",
                                         contact=SimpleNamespace(name="C", id=1)),
    "contacts/upload_contacts.html": dict(platform_admin=True, tid_scope="demo"),
    "trunks/trunks.html": dict(platform_admin=True, tid_scope="demo", used=0, limit=5, rows=[], providers=[], dids=None),
    "extens/extens.html": dict(platform_admin=True, tid_scope="demo", departments=[], selected_department="",
                               extens=[]),
    "users/user_edit.html": dict(user=None),
}

fails = []
print("== parse ==")
for f in sorted(files):
    try:
        env.get_template(f)
        print("OK  ", f)
    except Exception as e:
        fails.append(f)
        print("FAIL", f, "->", repr(e))

print("== render ==")
for f, c in ctx.items():
    try:
        env.get_template(f).render(**c)
        print("OK  ", f)
    except Exception as e:
        fails.append(f)
        print("FAIL", f, "->", repr(e))

print("RESULT:", "ALL OK" if not fails else "FAILURES: %s" % fails)

extra = {
    "admin/tenant_queue.html": dict(tenant=tenant(), rows=[], edit=SimpleNamespace(name="q1", strategy="ringall", maxlen=0, timeout=0, retry=0, wrapuptime=0, weight=0, context="demo-inbound", musicclass="default", announce="", autofill="yes", ringinuse="no", joinempty="no", leavewhenempty="no"), new=False, members=[("1", "100", "Ivan", 0, 0)], free_extens=[("200",)]),
    "admin/tenant_dids.html": dict(tenant=tenant(), rows=[row(2)], trunks=[("sip:demo", "Demo", "74951234567")]),
    "admin/tenant_trunks.html": dict(tenant=tenant(), rows=[row(8)], scope="tenant", edit_row=("1", "Demo", "1.2.3.4", "5060", "sip", "alaw", "", "1")),
    "admin/tenant.html": dict(tenant=tenant()),
}
for f, c in extra.items():
    try:
        env.get_template(f).render(**c)
        print("OK  ", f)
    except Exception as e:
        fails.append(f)
        print("FAIL", f, "->", repr(e))

for f, c in {"users/user_edit.html": dict(user=SimpleNamespace(username="u", fio="F", phone="7", is_admin=1))}.items():
    try:
        env.get_template(f).render(**c)
        print("OK  ", f, "(admin case)")
    except Exception as e:
        fails.append(f)
        print("FAIL", f, "->", repr(e))

sys.exit(1 if fails else 0)