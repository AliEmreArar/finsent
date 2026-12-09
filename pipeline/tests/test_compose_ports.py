"""docker-compose.yml publishes every port on 127.0.0.1 only: the home copy acts as its owner without a sign-in
and the databases keep their development passwords, so none may be reachable from the rest of the network."""
from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parents[2] / "docker-compose.yml"


def test_every_published_port_is_local_only():
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    ports = [(name, str(p)) for name, s in services.items() for p in s.get("ports", [])]
    assert ports, "no published ports found"
    assert [x for x in ports if not x[1].startswith("127.0.0.1:")] == []
