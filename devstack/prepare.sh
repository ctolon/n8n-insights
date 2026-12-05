set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"; PY=~/.venvs/n8n-insights/bin/python
$PY "$HERE/seed_demo.py" postgresql+psycopg://n8n:n8n-dev-pass@127.0.0.1:55432/n8n
cd "$HERE/.." && $PY - <<'PY'
from ldap3 import Server, Connection, SUBTREE
c = Connection(Server("ldap://127.0.0.1:53893"), "cn=svc-n8n-insights,ou=svcaccts,ou=users,dc=example,dc=test", "svc-dev-pass")
print("svc bind:", c.bind())
for flt in ("(cn=ayse)", "(uid=ayse)"):
    c.search("dc=example,dc=test", flt, SUBTREE, attributes=["cn", "mail", "memberOf", "givenName", "sn"])
    print(flt, [(e["dn"], dict(e["attributes"])) for e in c.response if e.get("type") == "searchResEntry"])
PY
