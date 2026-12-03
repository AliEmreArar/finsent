"""The example settings file is committed to a public repository: nothing real may be in it."""
import re
from pathlib import Path

EXAMPLE = Path(__file__).resolve().parents[2] / ".env.example"
# what looks like a secret or says where a private service is
SENSITIVE = re.compile(r"KEY|TOKEN|PASSWORD|SECRET|CLOUD_DB_|ACCESS_AUD|ACCESS_TEAM|OWNER_EMAILS|INVITE_CODE|PUBLIC_URL|CLOUD_URL|JARVIS_URL")
# the values of the local development stack, which are not secrets
LOCAL_DEFAULTS = {"MYSQL_PASSWORD": "finsent", "MYSQL_ROOT_PASSWORD": "rootpw", "AIRFLOW_ADMIN_PASSWORD": "admin",
                  "AWS_ACCESS_KEY_ID": "finsent", "AWS_SECRET_ACCESS_KEY": "finsent-dev-secret"}


def test_the_example_file_holds_no_real_values():
    filled = []
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)                  # commented-out lines are skipped
        if not m:
            continue
        key, value = m.group(1), m.group(2).split(" #")[0].strip()
        if SENSITIVE.search(key) and value and LOCAL_DEFAULTS.get(key) != value:
            filled.append(key)
    assert not filled, f".env.example has values for {filled}: they belong in .env, which is not committed"
