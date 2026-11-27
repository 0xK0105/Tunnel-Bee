from tunnel_bee.discovery import parse_discovery_output, parse_proc_net_tcp, parse_ss, remote_target
from tunnel_bee.forwarding import candidate_local_ports
from tunnel_bee.ssh import parse_target

SS_OUTPUT = """\
LISTEN 0      4096   127.0.0.53%lo:53        0.0.0.0:*
LISTEN 0      128          0.0.0.0:22        0.0.0.0:*    users:(("sshd",pid=812,fd=3))
LISTEN 0      511        127.0.0.1:3000      0.0.0.0:*    users:(("node",pid=1200,fd=21))
LISTEN 0      128             [::]:22           [::]:*    users:(("sshd",pid=812,fd=4))
LISTEN 0      511            [::1]:5432         [::]:*    users:(("postgres",pid=99,fd=6))
LISTEN 0      511                *:8080             *:*    users:(("java",pid=7,fd=9),("java",pid=8,fd=9))
LISTEN 0      5      192.168.1.200:9000      0.0.0.0:*
"""


def test_parse_ss():
    ports = parse_ss(SS_OUTPUT)
    assert sorted(ports) == [22, 53, 3000, 5432, 8080, 9000]
    assert ports[22].addresses == {"0.0.0.0", "::"}
    assert ports[22].processes == {"sshd"}
    assert ports[53].addresses == {"127.0.0.53"}
    assert ports[8080].processes == {"java"}


def test_targets():
    ports = parse_ss(SS_OUTPUT)
    assert ports[22].target == "127.0.0.1"
    assert ports[3000].target == "127.0.0.1"
    assert ports[5432].target == "::1"
    assert ports[53].target == "127.0.0.53"
    assert ports[8080].target == "127.0.0.1"
    assert ports[9000].target == "192.168.1.200"
    assert remote_target({"::"}) == "::1"
    assert remote_target({"::ffff:127.0.0.1"}) == "127.0.0.1"


PROC_TCP = """\
  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode
   0: 0100007F:0BB8 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 1 1
   1: 00000000:0016 00000000:0000 0A 00000000:00000000 00:00000000 00000000     0        0 2 1
   2: 0100007F:0BB8 0100007F:D1F2 01 00000000:00000000 00:00000000 00000000  1000        0 3 1
"""
PROC_TCP6 = """\
  sl  local_address                         remote_address                        st
   0: 00000000000000000000000001000000:1538 00000000000000000000000000000000:0000 0A 0
"""


def test_proc_fallback():
    out = "__TB_PROC4__\n" + PROC_TCP + "__TB_PROC6__\n" + PROC_TCP6
    ports = parse_discovery_output(out)
    assert sorted(ports) == [22, 3000, 5432]
    assert ports[3000].addresses == {"127.0.0.1"}
    assert ports[5432].addresses == {"::1"}


def test_ss_path():
    ports = parse_discovery_output(SS_OUTPUT + "__TB_SS_OK__\n")
    assert 3000 in ports


def test_proc_ignores_non_listen():
    assert list(parse_proc_net_tcp(PROC_TCP, ipv6=False)) == [3000, 22]


def test_candidate_ports():
    assert list(candidate_local_ports(8000))[:3] == [8000, 18000, 18001]
    assert list(candidate_local_ports(80))[:2] == [80, 10080]
    assert list(candidate_local_ports(8000, preferred=18005))[:2] == [18005, 8000]
    assert next(iter(candidate_local_ports(60000))) == 60000
    assert all(p <= 65535 for p in candidate_local_ports(60000))


def test_parse_target():
    assert parse_target("enoal@debian-koios") == ("enoal", "debian-koios", None)
    assert parse_target("root@10.0.0.1:2222") == ("root", "10.0.0.1", 2222)
    assert parse_target("myalias") == (None, "myalias", None)
    assert parse_target("u@[fe80::1]:22") == ("u", "fe80::1", 22)
    assert parse_target("fe80::1") == (None, "fe80::1", None)
