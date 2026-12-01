"""Tests for myguy_security.py: python3 -m unittest discover -s configuration_management/files"""

import datetime as dt
import json
import os
import tempfile
import unittest

import myguy_security as ms

MIN, HOUR, DAY = ms.MIN, ms.HOUR, ms.DAY
# Sat 17 Oct 2026, 08:00 in Amsterdam (06:00 UTC)
NOW = int(dt.datetime(2026, 10, 17, 6, 0, tzinfo=dt.timezone.utc).timestamp()) * 10**9


def waf_entry(ip, path="/api/v1/tasks?q=1", status=404, rules=("942100",), agent="sqlmap/1.7",
              flagged=True, entry="AAAA1111"):
    """A ModSecurity JSON audit line (SecAuditLogFormat JSON), as Promtail ships it."""
    ids = list(rules) + (["949110"] if flagged else [])
    return json.dumps({"transaction": {
        "client_ip": ip, "time_stamp": "Sat Oct 17 06:00:00 2026", "unique_id": entry,
        "request": {"method": "GET", "uri": path, "headers": {"Host": "akalimu.com", "User-Agent": agent}},
        "response": {"http_code": status, "headers": {}},
        "messages": [{"message": "m", "details": {"ruleId": rule, "severity": "2"}} for rule in ids]}},
        separators=(",", ":"))


# A real line from ModSecurity 3.0.17 + CRS 4.0.0 (local nginx, documentation IP)
REAL_LINE = '{"transaction":{"client_ip":"203.0.113.7","time_stamp":"Fri Oct  9 20:19:57 2026","server_id":"9c4c93100cf9d0ae5392c296aefcdf5ec9892d69","client_port":0,"host_ip":"127.0.0.1","host_port":18090,"unique_id":"179156999755.849453","is_interrupted":false,"request":{"method":"GET","http_version":"1.1","hostname":"127.0.0.1","uri":"/api/v1/tasks?q=1%27%20OR%201%3D1--","headers":{"Host":"127.0.0.1:18090","User-Agent":"sqlmap/1.7","Accept":"*/*","X-Forwarded-For":"203.0.113.7"}},"response":{"http_code":200,"headers":{"Server":"nginx/1.31.6\\u0000","Date":"Fri, 09 Oct 2026 18:19:57 GMT","Content-Length":"2","Content-Type":"text/plain","Connection":"keep-alive"}},"producer":{"modsecurity":"ModSecurity v3.0.17 (MacOSX)","connector":"ModSecurity-nginx v1.0.3","secrules_engine":"DetectionOnly","components":["OWASP_CRS/4.0.0\\""]},"messages":[{"message":"Found User-Agent associated with security scanner","details":{"match":"Matched \\"Operator `PmFromFile\' with parameter `scanners-user-agents.data\' against variable `REQUEST_HEADERS:User-Agent\' (Value: `sqlmap/1.7\' )","reference":"o0,6v83,10","ruleId":"913100","file":"/etc/nginx/modsecurity/owasp-crs/rules/REQUEST-913-SCANNER-DETECTION.conf","lineNumber":"38","data":"Matched Data: sqlmap found within REQUEST_HEADERS:User-Agent: sqlmap/1.7","severity":"2","ver":"OWASP_CRS/4.0.0","rev":"","tags":["application-multi","language-multi","platform-multi","attack-reputation-scanner","paranoia-level/1","OWASP_CRS","capec/1000/118/224/541/310","PCI/6.5.10"],"maturity":"0","accuracy":"0"}},{"message":"Host header is a numeric IP address","details":{"match":"Matched \\"Operator `Rx\' with parameter `(?:^([\\\\d.]+|\\\\[[\\\\da-f:]+\\\\]|[\\\\da-f:]+)(:[\\\\d]+)?$)\' against variable `REQUEST_HEADERS:Host\' (Value: `127.0.0.1:18090\' )","reference":"o0,15o0,9o9,6v55,15","ruleId":"920350","file":"/etc/nginx/modsecurity/owasp-crs/rules/REQUEST-920-PROTOCOL-ENFORCEMENT.conf","lineNumber":"772","data":"127.0.0.1:18090","severity":"4","ver":"OWASP_CRS/4.0.0","rev":"","tags":["application-multi","language-multi","platform-multi","attack-protocol","paranoia-level/1","OWASP_CRS","capec/1000/210/272","PCI/6.5.10"],"maturity":"0","accuracy":"0"}}]}}'


class FakeSources:
    """Answers queries from canned data, keyed by job (and filters)."""

    def __init__(self):
        self.logs = {}       # job -> [(ts, labels, line)]
        self.vectors = []    # (substring of query, [(labels, value)])

    def add(self, job, ts, line, **labels):
        self.logs.setdefault(job, []).append((ts, labels, line))

    def lines(self, query, start, end):
        job = query.split('job="')[1].split('"')[0]
        out = [x for x in self.logs.get(job, []) if start <= x[0] < end]
        for flt in query.split("|=")[1:]:
            needle = flt.strip().split('"', 1)[1].rsplit('"', 1)[0].replace('\\"', '"')
            out = [x for x in out if needle in x[2]]
        return sorted(out, key=lambda x: x[0])

    def loki_vector(self, query, at):
        for needle, vector in self.vectors:
            if needle in query:
                return vector
        return []

    prom_vector = loki_vector


class TempState(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.settings = {"state_dir": self.dir.name, "app_ssh_host": "172.0.0.1", "app_vpc_ip": "10.0.0.2",
                         "monitoring_vpc_ip": "10.0.0.3"}
        self.sent = []
        self.src = FakeSources()

    def tearDown(self):
        self.dir.cleanup()

    def send(self, text):
        self.sent.append(text)


class ParseTest(unittest.TestCase):
    def test_waf_entry(self):
        d = ms.parse_waf(1, waf_entry("203.0.113.7", status=200))
        self.assertEqual(d["ip"], "203.0.113.7")
        self.assertEqual(d["path"], "/api/v1/tasks", "query string dropped")
        self.assertEqual((d["method"], d["status"], d["agent"]), ("GET", 200, "sqlmap/1.7"))
        self.assertTrue(d["flagged"] and d["serious"])
        self.assertEqual(d["kinds"], ["SQL injection"])

    def test_real_modsecurity_line(self):
        d = ms.parse_waf(1, REAL_LINE)
        self.assertEqual((d["ip"], d["method"], d["path"], d["status"], d["agent"]),
                         ("203.0.113.7", "GET", "/api/v1/tasks", 200, "sqlmap/1.7"))
        self.assertEqual(d["kinds"], ["protocol", "scanner"])
        self.assertFalse(d["serious"])

    def test_not_an_audit_line(self):
        self.assertIsNone(ms.parse_waf(1, "---AAAA1111---A--"))
        self.assertIsNone(ms.parse_waf(1, '{"transaction":{"client_ip":"nope"}}'))

    def test_low_score_protocol_warning_is_not_flagged(self):
        d = ms.parse_waf(1, waf_entry("203.0.113.7", rules=("920170",), flagged=False))
        self.assertFalse(d["flagged"] or d["serious"])
        self.assertEqual(d["kinds"], ["protocol"])

    def test_fail2ban(self):
        line = "2026-10-17 06:00:00,201 fail2ban.actions [812]: NOTICE  [nginx-modsecurity] Ban 203.0.113.7"
        self.assertEqual(ms.parse_fail2ban(1, line),
                         {"ts": 1, "jail": "nginx-modsecurity", "action": "Ban", "ip": "203.0.113.7"})
        self.assertIsNone(ms.parse_fail2ban(1, "NOTICE  [sshd] Ban not-an-ip"))

    def test_falco(self):
        line = json.dumps({"rule": "Terminal shell in container", "priority": "Notice",
                           "output_fields": {"proc.name": "bash", "container.name": "myguy_api_1"}})
        e = ms.parse_falco(1, line)
        self.assertEqual((e["rule"], e["process"], e["container"]), ("Terminal shell in container", "bash", "myguy_api_1"))
        self.assertIsNone(ms.parse_falco(1, "Falco initialized"))

    def test_untrusted_text_is_escaped_shortened_and_not_a_link(self):
        out = ms.code("<a href='https://evil.example'>click</a>" + "x" * 100, 30)
        self.assertTrue(out.startswith("<code>&lt;a href") and out.endswith("…</code>"))
        self.assertNotIn("<a ", out)


class AttackTest(TempState):
    def hits(self, ip, n, start, status=404, rules=("942100",)):
        for i in range(n):
            self.src.add("modsecurity", start + i * MIN // 2, waf_entry(ip, status=status, rules=rules))

    def check(self, now=NOW, state=None):
        state = {} if state is None else state
        ms.check(self.src, self.settings, state, now, self.send)
        return state

    def test_banned_attacker_is_left_to_fail2ban(self):
        self.hits("203.0.113.7", 8, NOW - 9 * MIN)
        self.src.add("fail2ban", NOW - 8 * MIN, "NOTICE  [nginx-modsecurity] Ban 203.0.113.7", jail="nginx-modsecurity")
        self.check()
        self.assertEqual(self.sent, [])

    def test_unbanned_attacker_needs_a_look_once(self):
        self.hits("203.0.113.7", 8, NOW - 9 * MIN)
        state = self.check()
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertIn("<code>203.0.113.7</code>", msg)
        self.assertIn("fail2ban hasn't banned it", msg)
        self.assertIn("SQL injection", msg)
        self.assertIn("sudo fail2ban-client set manual banip 203.0.113.7", msg)
        self.check(NOW + 5 * MIN, state)
        self.assertEqual(len(self.sent), 1, "nothing new: no repeat")

    def test_new_attacker_gets_a_grace_period_for_fail2ban(self):
        self.hits("203.0.113.7", 8, NOW - 3 * MIN)
        self.check()
        self.assertEqual(self.sent, [])

    def test_succeeded_serious_request_is_sent_at_once_even_if_banned(self):
        self.src.add("modsecurity", NOW - MIN, waf_entry("203.0.113.7", status=200, agent="<script>evil.example</script>"))
        self.src.add("fail2ban", NOW - MIN, "NOTICE  [manual] Ban 203.0.113.7", jail="manual")
        self.check()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("answered without an error", self.sent[0])
        self.assertIn("<code>&lt;script&gt;evil.example&lt;/script&gt;</code>", self.sent[0])
        self.assertNotIn("<script>", self.sent[0])

    def test_sign_in_abuse(self):
        self.src.vectors.append(("/api/v1/auth/", [({"remote_addr": "198.51.100.2"}, 12)]))
        self.check()
        self.assertIn("sign-in calls", self.sent[0])
        self.assertIn("<code>198.51.100.2</code>", self.sent[0])

    def test_attack_ending_is_summarised(self):
        self.hits("203.0.113.7", 8, NOW - 9 * MIN)
        state = self.check()
        later = NOW + 45 * MIN
        self.check(later, state)
        self.assertEqual(len(self.sent), 2)
        self.assertIn("Attack ended", self.sent[1])
        self.assertIn("8 flagged in total", self.sent[1])
        self.assertNotIn("203.0.113.7", state["attacks"])

    def test_heartbeat(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.check()
        self.assertIn("check ok", out.getvalue())


class ReportTest(TempState):
    """GitHub reports of ended attacks: what it was, whether it got
    through, what stopped it, and no personal data."""
    IP = "203.0.113.7"

    def access(self, ts, status, uri="/api/v1/tasks", method="GET", ip=IP):
        self.src.add("nginx_access", ts, json.dumps(
            {"remote_addr": ip, "method": method, "uri": uri, "status": status}, separators=(",", ":")))

    def attack(self, status=404, path="/api/v1/tasks?q=1", agent="sqlmap/1.7"):
        """8 flagged requests, unbanned for 9 minutes: it needs a look."""
        for i in range(8):
            ts = NOW - 9 * MIN + i * MIN // 2
            self.src.add("modsecurity", ts, waf_entry(self.IP, path=path, status=status, agent=agent))
            self.access(ts, status)

    def episode(self, banned_at=None, refused=0, quiet=lambda: None):
        if banned_at:
            self.src.add("fail2ban", banned_at, f"NOTICE  [nginx-modsecurity] Ban {self.IP}")
            for i in range(refused):
                self.access(banned_at + MIN + i, 444)
        state, filed = {}, []
        ms.check(self.src, self.settings, state, NOW, self.send, file_report=filed.append)
        self.assertEqual(filed, [], "no report while it goes on")
        quiet()
        ms.check(self.src, self.settings, state, NOW + 45 * MIN, self.send, file_report=filed.append)
        self.assertEqual((len(filed), state["reports"]), (1, []))
        return filed[0]

    def no_personal_data(self, report):
        text = report["title"] + report["body"]
        for secret in (self.IP, "sqlmap/1.7", "victim@example.com", "q=1"):
            self.assertNotIn(secret, text)

    def test_banned_attack(self):
        self.settings["country"] = lambda ip: "NL"
        self.attack()
        r = self.episode(banned_at=NOW + 2 * MIN, refused=3)
        self.assertIn("SQL injection", r["title"])
        self.assertIn("(stopped, banned)", r["title"])
        self.assertIn("trying to make the database run the attacker's query", r["body"])
        self.assertIn("**No.**", r["body"])
        self.assertIn("**Banned** by fail2ban (nginx-modsecurity)", r["body"])
        self.assertIn("refused 3 request(s) from it (444)", r["body"])
        self.assertIn("**From:** NL", r["body"])
        self.assertIn("**Tool:** sqlmap", r["body"])
        self.assertIn("`GET /api/v1/tasks` ×8", r["body"])
        self.assertEqual((r["labels"], r["open"]), (["security-report"], False))
        self.no_personal_data(r)

    def test_attack_that_got_through_stays_open(self):
        self.attack(status=200)
        r = self.episode()
        self.assertIn("possibly got through", r["title"])
        self.assertIn("**Possibly.** 8 serious request(s)", r["body"])
        self.assertIn("Not banned or throttled", r["body"])
        self.assertEqual((r["labels"], r["open"]), (["security-report", "possibly-successful"], True))

    def test_throttled_sign_in_abuse(self):
        self.src.vectors.append(("/api/v1/auth/", [({"remote_addr": self.IP}, 30)]))
        for i in range(30):
            self.access(NOW - 5 * MIN + i, 429 if i >= 10 else 200, uri="/api/v1/auth/request-code", method="POST")
        r = self.episode(quiet=self.src.vectors.clear)
        self.assertIn("sign-in abuse", r["title"])
        self.assertIn("(stopped, throttled)", r["title"])
        self.assertIn("**Throttled**: 20 request(s)", r["body"])
        self.assertIn("30 sign-in calls", r["body"])
        self.no_personal_data(r)

    def test_attacker_text_is_scrubbed(self):
        self.attack(path=f"/u/victim%40example.com/{self.IP}/`x`/" + "a" * 30)
        r = self.episode(banned_at=NOW + 2 * MIN)
        self.assertIn("`GET /u/<email>/<ip>/x/<token>` ×8", r["body"])
        self.no_personal_data(r)

    def test_scrub(self):
        self.assertEqual(ms.scrub("/a%0Ab%09c"), "/abc", "no line breaks or tabs")
        self.assertEqual(ms.scrub("/x/2001:db8::1/y"), "/x/<ip>/y")
        self.assertEqual(len(ms.scrub("/" + "ab/" * 60)), 81)

    def test_filing(self):
        filed = []
        state = {"reports": [{"at": NOW, "title": "t", "body": "b", "labels": [], "open": False}]}
        ms.github_reports(state, NOW, filed.append, self.send)
        self.assertEqual((len(filed), state["reports"]), (1, []))

    def test_refused_report_is_retried_then_dropped_with_a_message(self):
        def refuse(report):
            raise OSError("HTTP Error 401: Unauthorized")
        state = {"reports": [{"at": NOW, "title": "t", "body": "b", "labels": [], "open": False}]}
        ms.github_reports(state, NOW + HOUR, refuse, self.send)
        self.assertEqual((len(state["reports"]), self.sent), (1, []))
        ms.github_reports(state, NOW + 3 * DAY, refuse, self.send)
        self.assertEqual(state["reports"], [])
        self.assertIn("GitHub refused 1 attack report(s)", self.sent[0])
        self.assertIn("HTTP Error 401", self.sent[0])

    def test_not_configured(self):
        self.assertIsNone(ms.github({"github_repo": "", "github_token": ""}, False))
        state = {"reports": [{"at": NOW}]}
        ms.github_reports(state, NOW, None, self.send)
        self.assertEqual(state["reports"], [])


class SshTest(TempState):
    def login(self, ts, user, ip, host="app"):
        self.src.add("ssh", ts, f"Accepted publickey for {user} from {ip} port 50000 ssh2: ED25519 SHA256:abc", host=host)

    def check(self, now=NOW, state=None):
        state = {"ssh_since": NOW - 10 * MIN} if state is None else state
        ms.check(self.src, self.settings, state, now, self.send)
        return state

    def test_ci_key_outside_a_deploy(self):
        self.login(NOW - 2 * MIN, "myguy", "20.1.2.3")
        self.check()
        self.assertIn("no deploy was running", self.sent[0])

    def test_ci_key_during_a_deploy(self):
        self.src.add("deploy", NOW - 8 * MIN, "start run=42 scope=app services=api")
        self.login(NOW - 7 * MIN, "myguy", "20.1.2.3")
        self.login(NOW - 6 * MIN, "myguy", "10.0.0.2", host="monitoring")
        self.check()
        self.assertEqual(self.sent, [])

    def test_ops_from_a_new_ip_once(self):
        self.login(NOW - 2 * MIN, "ops", "198.51.100.9")
        state = self.check()
        self.assertIn("not seen in the last 8 days", self.sent[0])
        self.login(NOW + 2 * MIN, "ops", "198.51.100.9")
        self.check(NOW + 5 * MIN, state)
        self.assertEqual(len(self.sent), 1, "known now")

    def test_monitoring_only_through_the_app_server(self):
        self.login(NOW - 2 * MIN, "ops", "10.0.0.2", host="monitoring")
        self.login(NOW - 1 * MIN, "ops", "198.51.100.9", host="monitoring")
        self.check()
        self.assertEqual(len(self.sent), 1)
        self.assertIn("<code>198.51.100.9</code>", self.sent[0])
        self.assertNotIn("10.0.0.2</code>", self.sent[0])

    def test_bot_key_only_from_the_monitoring_server(self):
        self.login(NOW - 3 * MIN, "myguy-bot", "10.0.0.3", host="app")
        self.check()
        self.assertEqual(self.sent, [], "the bot doing its job")
        self.login(NOW - 2 * MIN, "myguy-bot", "198.51.100.9", host="app")
        self.login(NOW - 1 * MIN, "myguy-bot", "10.0.0.2", host="monitoring")
        self.check(NOW + MIN)
        self.assertEqual(len(self.sent), 1)
        self.assertIn("<code>198.51.100.9</code>", self.sent[0])
        self.assertIn("myguy-bot", self.sent[0])
        self.assertEqual(self.sent[0].count("why:"), 2)

    def test_lines_seen_twice_alert_once(self):
        self.login(NOW - 1 * MIN, "root", "198.51.100.9")
        state = self.check()
        state["ssh_since"] = NOW - 5 * MIN   # overlapping window
        self.check(NOW + 1, state)
        self.assertEqual(len(self.sent), 1)


class SummaryTest(TempState):
    def populate(self):
        s = self.src
        s.vectors += [("avg_over_time(probe_success", [({}, 1.0)]),
                      ("sum_over_time((1 - min", [({}, 0)]),
                      ("probe_ssl_earliest", [({}, 61)]),
                      ("node_filesystem", [({"instance": "app"}, 42), ({"instance": "monitoring"}, 38)]),
                      ("node_memory", [({"instance": "app"}, 81), ({"instance": "monitoring"}, 77)]),
                      ("topk(1, sum by (method, uri)", [({"method": "GET", "uri": "/items"}, 3)]),
                      ("status >= 500", [({}, 3)]),
                      ("request-code", [({}, 38)]),
                      ("status=429", [({}, 2)]),
                      ("count by (remote_addr) (count_over_time({job=\"nginx_access\"} | json | uri =~",
                       [({"remote_addr": f"192.0.2.{i}"}, 1) for i in range(1, 5)]),
                      ("myguy_accounts", [({}, 1)])]
        for i in range(5):
            s.add("modsecurity", NOW - 3 * 60 * MIN + i * MIN, waf_entry("203.0.113.7", entry=f"A{i}"))
        s.add("modsecurity", NOW - 60 * MIN, waf_entry("198.51.100.2", rules=("913100",), entry="B1"))
        s.add("fail2ban", NOW - 170 * MIN, "NOTICE  [nginx-modsecurity] Ban 203.0.113.7", jail="nginx-modsecurity")
        s.add("ssh", NOW - 100 * MIN, "Accepted publickey for ops from 198.51.100.9 port 1 ssh2", host="app")
        s.add("ssh", NOW - 90 * MIN, "Invalid user admin from 192.0.2.44 port 2", host="app")
        s.add("sudo", NOW - 99 * MIN, "     ops : PWD=/tmp ; USER=root ; COMMAND=/usr/local/bin/appctl ps", host="app")
        s.add("sudo", NOW - 98 * MIN, "   myguy : PWD=/opt ; USER=root ; COMMAND=/bin/sh -c echo", host="app")
        s.add("falco", NOW - 50 * MIN, json.dumps({"rule": "Read sensitive file untrusted", "priority": "Warning"}))
        s.add("deploy", NOW - 300 * MIN, "start run=42 scope=app services=api,store-service")

    def test_daily_compares_with_yesterday_and_saves(self):
        self.populate()
        yesterday = {"kind": "daily", "date": "2026-10-16", "stats": {"waf": 9, "visitors": 4, "server_errors": 5}}
        ms.save_history(self.settings, [yesterday], dt.date(2026, 10, 17))
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("MyGuy daily summary: Sat 17 Oct", msg)
        self.assertIn("✅ <b>All clear</b>", msg)
        self.assertIn("Up 100% · certificate 61 days", msg)
        self.assertIn("WAF: 6 detections ↓ from 9 · 2 IPs · 0 got through", msg)
        self.assertIn("~4 real visitors =", msg)
        self.assertIn("Server errors: 3 ↓ from 5", msg)
        self.assertIn("• <code>203.0.113.7</code> · 5 hits, SQL injection · banned", msg)
        self.assertIn("SSH logins: ops 1", msg)
        self.assertIn("Failed SSH: 1 from 1 IP", msg)
        self.assertIn("sudo by ops: 1", msg)
        self.assertIn("Deploys: 1 (03:00)", msg)
        self.assertIn("Falco</b>: 1 warning", msg)
        self.assertNotIn("critical", msg)
        saved = ms.load_history(self.settings)
        self.assertEqual([r["date"] for r in saved], ["2026-10-16", "2026-10-17"])
        self.assertEqual(saved[-1]["stats"]["banned_ips"], ["203.0.113.7"])

    def test_telegram_admin_actions(self):
        self.populate()
        for line in ("admin event=ban target=1.1.1.1 ok=true by=telegram",
                     "admin event=block target=jane@example.com days=0 ok=true by=ssh:ops",
                     "admin event=suspend target=bob@example.com hours=12 ok=true by=telegram",
                     "admin event=refused target=ban 10.0.0.2 ok=false by=telegram"):
            self.src.add("admin", NOW - 30 * MIN, line, host="app")
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("Admin actions: 3 (<code>ban 1.1.1.1</code>, <code>block j***@example.com</code>, "
                      "<code>suspend b***@example.com</code>)", msg)
        self.assertNotIn("jane@example.com", msg)

    def test_needs_attention(self):
        self.populate()
        self.src.add("modsecurity", NOW - MIN, waf_entry("203.0.113.9", status=200, entry="C1"))
        ms.daily(self.src, self.settings, {"ssh_alert_log": [NOW - MIN]}, NOW, self.send)
        msg = self.sent[0]
        # The verdict comes first, before the sections
        self.assertLess(msg.index("⚠️ <b>Needs a look</b>"), msg.index("Health"))
        self.assertIn("• 1 unexpected SSH login\n", msg)
        self.assertIn("• 1 serious attack request answered without an error\n"
                      "   ↳ Sat 07:59 · <code>203.0.113.9</code> · <code>GET /api/v1/tasks</code> → 200 · SQL injection", msg)

    def test_unexpected_login_details_come_from_the_check(self):
        self.populate()
        state = {}
        self.src.add("ssh", NOW - 2 * MIN, "Accepted publickey for ops from 192.0.2.77 port 1 ssh2", host="app")
        self.src.add("ssh", NOW - MIN, "Accepted publickey for myguy from 192.0.2.78 port 1 ssh2", host="monitoring")
        ms.check(self.src, self.settings, state, NOW, self.send)
        ms.daily(self.src, self.settings, state, NOW + MIN, self.send)
        msg = self.sent[-1]
        self.assertIn("• 2 unexpected SSH logins\n"
                      "   ↳ Sat 07:58 · <code>ops@app</code> from <code>192.0.2.77</code> · ops from an IP not seen in 8 days\n"
                      "   ↳ Sat 07:59 · <code>myguy@monitoring</code> from <code>192.0.2.78</code> · CI key outside a deploy\n", msg)
        # The weekly carries them from the saved daily summary
        ms.weekly(self.src, self.settings, state, NOW + MIN, self.send)
        self.assertIn("↳ Sat 07:58 · <code>ops@app</code>", self.sent[-1])

    def test_details_are_capped(self):
        stats = {"unknown_logins": 5, "unknown_login_details": [
            ["Sat 07:5%d" % i, "ops", "app", "192.0.2.%d" % i, "", "x"] for i in range(3)]}
        text = ms.format_summary("t", stats, None)
        self.assertIn("   ↳ … and 2 more\n", text)

    def test_unreadable_source_is_named(self):
        class Broken(FakeSources):
            def prom_vector(self, query, at):
                raise OSError("down")
        self.src = Broken()
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("couldn't read: health", self.sent[0])

    def test_weekly_adds_up_the_days(self):
        records = []
        for n in range(7):
            date = dt.date(2026, 10, 17) - dt.timedelta(days=n)
            records.append({"kind": "daily", "date": date.isoformat(), "stats": {
                "waf": 10 + n, "uptime": 100.0, "bans": {"nginx-modsecurity": 1},
                "banned_ips": ["203.0.113.7"] if n < 2 else [], "kinds": {"scanner": 3, "SQL injection": 1},
                "deploys": [["13:20", "app"]], "top_ips": [["203.0.113.7", 5, "scanner", True]]}})
        records.append({"kind": "weekly", "date": "2026-10-10", "stats": {"waf": 50}})
        ms.save_history(self.settings, records, dt.date(2026, 10, 17))
        self.src.vectors.append(("[7d]", [({"remote_addr": f"192.0.2.{i}"}, 1) for i in range(22)]))
        ms.weekly(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("weekly summary: Sun 11 Oct – Sat 17 Oct", msg)
        self.assertIn("WAF: 91 detections ↑ from 50", msg)
        self.assertIn("Bans: 7", msg)
        self.assertIn("Repeat offenders: 1 IP banned", msg)
        self.assertNotIn("Covers", msg)
        self.assertIn("Busiest day: Sun (16 detections)", msg)
        self.assertIn("scanner 75%", msg)
        self.assertIn("Deploys: 7", msg)
        self.assertIn("~22 real visitors", msg)

    def test_summary_sends_weekly_on_saturdays(self):
        self.populate()
        self.assertEqual(dt.datetime.fromtimestamp(NOW / 1e9, ms.TZ).weekday(), 5)
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        ms.weekly(self.src, self.settings, {}, NOW, self.send)
        # A history still filling up is a note, not something to look at
        self.assertIn("Covers 1 of 7 days: summaries began Sat 17 Oct.", self.sent[1])
        self.assertIn("✅ <b>All clear</b>", self.sent[1])


    def test_weekly_names_a_missing_day(self):
        records = [{"kind": "daily", "date": (dt.date(2026, 10, 17) - dt.timedelta(days=n)).isoformat(),
                    "stats": {"waf": 1}} for n in range(7) if n != 3]
        ms.save_history(self.settings, records, dt.date(2026, 10, 17))
        ms.weekly(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("• 1 day with no daily summary", self.sent[0])
        self.assertNotIn("Covers", self.sent[0])


class InvestigateTest(TempState):
    def test_report(self):
        ip = "203.0.113.7"
        self.src.add("nginx_access", NOW - 5 * MIN, json.dumps({
            "remote_addr": ip, "method": "POST", "uri": "/api/v1/auth/request-code", "status": 429, "user_agent": "curl"},
            separators=(",", ":")))  # as nginx writes it
        self.src.add("modsecurity", NOW - 4 * MIN, waf_entry(ip, status=200))
        self.src.add("fail2ban", NOW - 3 * MIN, f"NOTICE  [nginx-modsecurity] Ban {ip}", jail="nginx-modsecurity")
        out = []
        ms.investigate(self.src, self.settings, ip, 24, NOW, out.append)
        text = "\n".join(out)
        self.assertIn("Requests: 1 (4xx 1)", text)
        self.assertIn("rate-limited (429): 1", text)
        self.assertIn("WAF: 1 flagged (SQL injection 1) · serious answered without an error: 1", text)
        self.assertIn("banned now by nginx-modsecurity", text)
        self.assertNotIn("Requests: none", text)
        self.assertIn(f"banip {ip}", text)


COUNTRIES = {"203.0.113.7": "CN", "198.51.100.2": "US", "198.51.100.9": "NL", "192.0.2.44": "RU"}


class CountryTest(TempState):
    def setUp(self):
        super().setUp()
        self.settings["country"] = lambda ip: COUNTRIES.get(ip, "NL" if ip.startswith("192.0.2.") else "")

    def test_attack_message_names_the_country(self):
        for i in range(8):
            self.src.add("modsecurity", NOW - 9 * MIN + i * MIN // 2, waf_entry("203.0.113.7"))
        ms.check(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("<code>203.0.113.7</code> (CN) · 8 flagged", self.sent[0])

    def test_ssh_alert_names_the_country(self):
        self.src.add("ssh", NOW - MIN, "Accepted publickey for ops from 198.51.100.9 port 1 ssh2", host="app")
        ms.check(self.src, self.settings, {"ssh_since": NOW - 10 * MIN}, NOW, self.send)
        self.assertIn("from <code>198.51.100.9</code> (NL)", self.sent[0])

    def test_summaries_count_countries_by_ip(self):
        SummaryTest.populate(self)
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("<code>203.0.113.7</code> CN · 5 hits", msg)
        self.assertIn("Attackers from (IPs): CN 1, RU 1, US 1", msg)
        self.assertIn("From: NL 4", msg)
        ms.weekly(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("Attackers from (IPs): CN 1, RU 1, US 1", self.sent[1])

    def test_investigate_names_the_country(self):
        out = []
        ms.investigate(self.src, self.settings, "203.0.113.7", 24, NOW, out.append)
        self.assertTrue(out[0].startswith("Investigate 203.0.113.7 (CN)"))

    def test_no_database_means_no_country(self):
        self.assertEqual(ms.country_lookup("/nonexistent/country.mmdb")("8.8.8.8"), "")
        self.assertEqual(ms.place({}, "8.8.8.8"), "<code>8.8.8.8</code>")

    @unittest.skipUnless(os.environ.get("GEOIP_TEST_DB"), "set GEOIP_TEST_DB to a DB-IP country .mmdb")
    def test_real_database(self):
        country = ms.country_lookup(os.environ["GEOIP_TEST_DB"])
        self.assertEqual((country("8.8.8.8"), country("10.0.0.5"), country("not-an-ip")), ("US", "", ""))


def auth_line(event, email, ip):
    """A line from the backend's sign-in log (logAuthEvent), as Loki has it."""
    return f'2026/10/17 06:00:00 auth event={event} email="{email}" ip={ip}'


class SignInTest(TempState):
    def add(self, ts, event, email, ip):
        self.src.add("containers", ts, auth_line(event, email, ip), service="api")

    def test_parse_and_mask(self):
        e = ms.parse_auth(1, auth_line("code_sent", "jane@example.com", "203.0.113.7"))
        self.assertEqual((e["event"], e["email"], e["ip"]), ("code_sent", "jane@example.com", "203.0.113.7"))
        self.assertIsNone(ms.parse_auth(1, '[GIN] 2026/10/17 | 200 | GET "/health"'))
        self.assertEqual(ms.mask("jane@example.com"), "j***@example.com")

    def test_ip_filter_is_exact(self):
        self.add(NOW - MIN, "code_sent", "a@example.com", "203.0.113.70")
        self.add(NOW - MIN, "code_sent", "b@example.com", "203.0.113.7")
        self.assertEqual([e["email"] for e in ms.auth_events(self.src, NOW - DAY, NOW, ip="203.0.113.7")],
                         ["b@example.com"])

    def test_investigate_ip_lists_addresses_tried(self):
        for i, who in enumerate(["a@example.com", "b@example.com", "a@example.com"]):
            self.add(NOW - (i + 1) * MIN, "code_sent", who, "203.0.113.7")
        out = []
        ms.investigate(self.src, self.settings, "203.0.113.7", 24, NOW, out.append)
        text = "\n".join(out)
        self.assertIn("Sign-in addresses tried from this IP: 2", text)
        self.assertIn("a@example.com", text)

    def test_investigate_email(self):
        for i in range(6):
            self.add(NOW - (i + 1) * MIN, "code_sent" if i < 5 else "limited", "jane@example.com", f"203.0.113.{i % 3 + 1}")
        out = []
        ms.investigate_email(self.src, self.settings, "jane@example.com", 24, NOW, out.append)
        text = "\n".join(out)
        self.assertIn("Steps: code_sent 5, limited 1", text)
        self.assertIn("From 3 IP(s)", text)
        self.assertIn("email-bombing", text)

    def test_sign_in_abuse_message_names_masked_addresses(self):
        self.src.vectors.append(("/api/v1/auth/", [({"remote_addr": "198.51.100.2"}, 12)]))
        for i, who in enumerate(["jane@example.com", "joe@example.org"]):
            self.add(NOW - (i + 1) * MIN, "code_sent", who, "198.51.100.2")
        ms.check(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("tried 2 address(es)", self.sent[0])
        self.assertIn("<code>j***@example.com</code>", self.sent[0])
        self.assertNotIn("jane@example.com", self.sent[0])

    def test_daily_sign_in_and_refused(self):
        self.src.vectors.append(('status="444"', [({}, 17)]))
        for i in range(6):
            self.add(NOW - (i + 1) * MIN, "code_sent", "jane@example.com", f"203.0.113.{i + 1}")
        self.add(NOW - 30 * MIN, "signed_in", "joe@example.org", "198.51.100.9")
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("Refused from banned IPs: 17", msg)
        self.assertIn("Codes to 1 address from 6 IPs · 1 signed in\n", msg)
        self.assertIn("Most codes: <code>j***@example.com</code> ×6", msg)
        self.assertNotIn("jane@example.com", msg)


def limit_line(action, user_id, username, email):
    """A rate-limit refusal as the services log it (ratelimit packages)."""
    return f'2026/10/17 06:00:00 limit event=hit action={action} user={user_id} username="{username}" email="{email}"'


class AccountsTest(TempState):
    def auth(self, ts, event, email, ip, user=""):
        line = auth_line(event, email, ip) + (f' user="{user}"' if user else "")
        self.src.add("containers", ts, line, service="api")

    def limit(self, ts, action, user_id, username, email, service="api"):
        self.src.add("containers", ts, limit_line(action, user_id, username, email), service=service)

    def test_parse_names_who_signed_in(self):
        e = ms.parse_auth(1, auth_line("signed_in", "jane@example.com", "203.0.113.7") + ' user="jane"')
        self.assertEqual((e["event"], e["ip"], e["user"]), ("signed_in", "203.0.113.7", "jane"))
        self.assertEqual(ms.parse_auth(1, auth_line("code_sent", "a@b.com", "203.0.113.7"))["user"], "")

    def test_accounts_to_review(self):
        # Signed in from an IP that was banned the day before
        self.src.add("fail2ban", NOW - 30 * HOUR, "NOTICE  [nginx-4xx] Ban 203.0.113.7", jail="nginx-4xx")
        self.auth(NOW - HOUR, "signed_in", "jane@example.com", "203.0.113.7", "jane")
        self.auth(NOW - HOUR, "code_sent", "kim@example.com", "203.0.113.7")  # no session: not listed
        self.auth(NOW - HOUR, "signed_in", "ok@example.com", "198.51.100.9", "ok")
        # Over a limit twice (two services), and once (not listed)
        self.limit(NOW - 3 * HOUR, "post", 12, "bob", "bob@example.com")
        self.limit(NOW - 2 * HOUR, "message", 12, "bob", "bob@example.com", service="chat-websocket-service")
        self.limit(NOW - 2 * HOUR, "message", 13, "ann", "ann@example.com", service="chat-websocket-service")
        # Three new accounts from one IP
        for i, who in enumerate(["x1", "x2", "x3"]):
            self.auth(NOW - (i + 1) * MIN, "signed_up", f"{who}@example.com", "192.0.2.5", who)

        review = ms.accounts_to_review(self.src, NOW - DAY, NOW)
        by = {a["email"]: a for a in review}
        self.assertEqual(set(by), {"jane@example.com", "bob@example.com",
                                   "x1@example.com", "x2@example.com", "x3@example.com"})
        self.assertEqual(by["jane@example.com"]["user"], "jane")
        self.assertEqual(by["jane@example.com"]["reasons"], ["signed in from banned IP 203.0.113.7"])
        self.assertEqual(by["bob@example.com"]["reasons"], ["over the limit 2× (post 1, message 1)"])
        self.assertEqual(by["x2@example.com"]["reasons"], ["one of 3 new accounts from 192.0.2.5"])

        out = []
        ms.caught(self.src, 24, NOW, out.append)
        text = "\n".join(out)
        self.assertIn("jane · j***@example.com\n  - signed in from banned IP 203.0.113.7", text)
        self.assertIn("bob · b***@example.com", text)
        self.assertNotIn("jane@example.com", text)

    def test_nobody_to_review(self):
        out = []
        ms.caught(self.src, 24, NOW, out.append)
        self.assertIn("None:", "\n".join(out))

    def test_daily_lists_accounts_to_review(self):
        self.limit(NOW - 3 * HOUR, "post", 12, "bob<b>", "bob@example.com")
        self.limit(NOW - 2 * HOUR, "book", 12, "bob<b>", "bob@example.com")
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        msg = self.sent[0]
        self.assertIn("Needs a look", msg)
        self.assertIn("1 account to review (/caught for all)", msg)
        self.assertIn("↳ bob&lt;b&gt; (<code>b***@example.com</code>) · over the limit 2× (post 1, book 1)", msg)
        self.assertNotIn("bob@example.com", msg)


class NowTest(TempState):
    def text(self, fn):
        out = []
        fn(self.src, NOW, out.append)
        return "\n".join(out)

    def test_health(self):
        v = self.src.vectors
        v.append(("probe_success", [({"instance": "https://akalimu.com/"}, 1), ({"instance": "https://akalimu.com/health"}, 0)]))
        v.append(("probe_duration_seconds", [({"instance": "https://akalimu.com/"}, 0.21)]))
        v.append(("probe_ssl_earliest_cert_expiry", [({}, 40.6)]))
        v.append(("podman_container_state", [({"name": "myguy_api_1"}, 2), ({"name": "myguy_chat_1"}, 5)]))
        v.append(("podman_container_started_seconds", [({"name": "myguy_api_1"}, NOW / 1e9 - 600),
                                                       ({"name": "myguy_chat_1"}, NOW / 1e9 - 3 * 86400)]))
        v.append(("node_cpu_seconds_total", [({"instance": "app"}, 12)]))
        v.append(("node_memory_MemAvailable_bytes", [({"instance": "app"}, 61), ({"instance": "monitoring"}, 80)]))
        v.append(("node_filesystem_avail_bytes", [({"instance": "app"}, 45)]))
        v.append(("status >= 500", [({}, 3)]))
        self.src.add("deploy", NOW - 2 * HOUR, "start run=123 scope=app")
        self.src.add("deploy", NOW - 2 * HOUR + 5 * MIN, "end run=123")
        text = self.text(ms.health_now)
        self.assertIn("Site https://akalimu.com/: up, answered in 210 ms", text)
        self.assertIn("Site https://akalimu.com/health: DOWN", text)
        self.assertIn("Certificate: 40 days left", text)
        self.assertIn("✓ myguy_api_1: running, started 10 min ago (restarted in the last hour)", text)
        self.assertIn("✗ myguy_chat_1: exited, started 3 d ago", text)
        self.assertIn("Server app: CPU 12%, memory 61%, disk 45%", text)
        self.assertIn("Server monitoring: CPU —, memory 80%, disk —", text)
        self.assertIn("Server errors (5xx), last hour: 3", text)
        self.assertIn("Last deploy: ", text)
        self.assertIn("(2 h ago) scope=app", text)

    def test_health_counts_sign_in_emails(self):
        self.src.add("containers", NOW - HOUR, auth_line("code_sent", "a@example.com", "198.51.100.4"), service="api")
        self.src.add("containers", NOW - HOUR, "[mailer] sending login code failed: dial tcp: timeout", service="api")
        self.assertIn("Sign-in emails today: 1 sent, ⚠️ 1 failed", self.text(ms.health_now))

    def test_errors_by_endpoint(self):
        self.src.vectors.append(("status >= 500", [
            ({"method": "GET", "uri": "/api/v1/tasks/12", "status": "500"}, 3),
            ({"method": "GET", "uri": "/api/v1/tasks/40", "status": "500"}, 2),
            ({"method": "POST", "uri": "/store/api/v1/items", "status": "502"}, 1)]))
        out = []
        ms.errors_report(self.src, 1, NOW, out.append)
        text = "\n".join(out)
        self.assertIn("Server errors (5xx): 6", text)
        self.assertIn("      5  500  GET /api/v1/tasks/:id", text)
        self.assertIn("      1  502  POST /store/api/v1/items", text)

    def test_slowest_endpoints(self):
        self.src.vectors.append(("quantile_over_time", [
            ({"method": "GET", "uri": "/api/v1/tasks/1"}, 0.9), ({"method": "GET", "uri": "/api/v1/tasks/2"}, 1.4),
            ({"method": "GET", "uri": "/api/v1/profile"}, 0.05), ({"method": "POST", "uri": "/api/v1/rare"}, 9)]))
        self.src.vectors.append(("count_over_time", [
            ({"method": "GET", "uri": "/api/v1/tasks/1"}, 4), ({"method": "GET", "uri": "/api/v1/tasks/2"}, 3),
            ({"method": "GET", "uri": "/api/v1/profile"}, 50), ({"method": "POST", "uri": "/api/v1/rare"}, 1)]))
        out = []
        ms.slow_report(self.src, 1, NOW, out.append)
        lines = [l.strip() for l in out[2:]]
        self.assertEqual(lines, ["1400 ms      7 calls  GET /api/v1/tasks/:id", "50 ms     50 calls  GET /api/v1/profile"],
                         "ids folded (the slowest, calls added up); too few calls left out")

    def test_health_says_what_it_couldnt_read(self):
        def down(*_):
            raise OSError("connection refused")
        self.src.prom_vector = down
        text = self.text(ms.health_now)
        self.assertIn("Site: couldn't read (connection refused)", text)
        self.assertIn("Last deploy: none in 8 days", text, "Loki parts still show")

    def test_now(self):
        v = self.src.vectors
        for needle, n in (('myguy_gigs{status="open"}', 4), ('myguy_listings{status="active"}', 7),
                          ('myguy_requests{status="active"}', 2), ('myguy_applications{status="pending"}', 3),
                          ('myguy_bookings{status="pending"}', 1), ("max(myguy_accounts)", 120),
                          ("myguy_gig_active_accounts_7d", 18)):
            v.append((needle, [({}, n)]))
        v.append(("[1h]", [({"remote_addr": f"192.0.2.{i}"}, 1) for i in range(5)]))
        v.append(("[8h]", [({"remote_addr": f"192.0.2.{i}"}, 1) for i in range(40)]))
        for event, who in (("signed_in", "a"), ("signed_up", "b"), ("code_sent", "a"), ("code_sent", "b")):
            self.src.add("containers", NOW - HOUR, auth_line(event, f"{who}@example.com", "198.51.100.4"), service="api")
        self.src.add("containers", NOW - HOUR, limit_line("post", 3, "bob", "bob@example.com"), service="api")
        text = self.text(ms.app_now)
        self.assertIn("Up: 4 gigs, 7 listings, 2 requests", text)
        self.assertIn("Waiting: 3 applications, 1 bookings", text)
        self.assertIn("Accounts: 120, 18 active in gigs this week", text)
        self.assertIn("Today: 2 sign-ins (1 new accounts), 2 codes sent", text)
        self.assertIn("Visitors: ~5 in the last hour, ~40 today", text)
        self.assertIn("Over a rate limit today: 1 time(s) (/caught)", text)

    def test_deals_today(self):
        for needle, n in (('myguy_gigs{status="completed"}) - ', 2), ('myguy_bookings{status="completed"}) - ', 1),
                          ('myguy_gigs{status="expired"}) - ', -1)):
            self.src.vectors.append((needle, [({}, n)]))
        text = self.text(ms.app_now)
        self.assertIn("Deals today: 2 gigs completed, 1 sales completed, 0 bookings approved", text)
        self.assertIn("Expired today with no reaction: 0 gigs", text, "reposts can make it negative: shown as 0")

    def test_daily_flags_sign_in_emails_that_failed(self):
        self.src.add("containers", NOW - HOUR, "[mailer] sending login code failed: auth", service="api")
        ms.daily(self.src, self.settings, {}, NOW, self.send)
        self.assertIn("1 sign-in email couldn't be sent (check SMTP; those people can't sign in)", self.sent[0])


class BombingTest(TempState):
    def request(self, minutes_ago, event, ip, email="jane@example.com"):
        self.src.add("containers", NOW - minutes_ago * MIN, auth_line(event, email, ip), service="api")

    def flood(self):
        for i in range(7):
            self.request(50 - i, "code_sent" if i < 5 else "limited", f"203.0.113.{i % 4 + 1}")

    def test_flood_from_several_ips_alerts_once(self):
        self.flood()
        for i in range(6):  # many codes, but one IP: not bombing
            self.request(40 - i, "code_sent", "198.51.100.1", "solo@example.com")
        dms, state = [], {}
        ms.check(self.src, self.settings, state, NOW, self.send, dms.append)
        channel = [m for m in self.sent if "email bombing" in m]
        self.assertEqual(len(channel), 1)
        self.assertIn("<code>j***@example.com</code> · 7 code requests from 4 IPs in the last hour", channel[0])
        self.assertIn("The full address and the /pause command are in your chat with the bot.", channel[0])
        self.assertNotIn("jane@example.com", channel[0])
        self.assertNotIn("s***@example.com", channel[0])
        self.assertEqual(len(dms), 1)
        self.assertIn("<code>/pause jane@example.com</code>", dms[0])
        self.assertNotIn("jane@example.com", json.dumps(state), "the state holds no address")

        self.sent.clear()
        ms.check(self.src, self.settings, state, NOW + 10 * MIN, self.send, dms.append)
        self.assertFalse([m for m in self.sent if "email bombing" in m], "told once")

    def test_already_paused_is_left(self):
        self.flood()
        self.request(1, "paused", "203.0.113.9")
        ms.check(self.src, self.settings, {}, NOW, self.send)
        self.assertFalse([m for m in self.sent if "email bombing" in m])

    def test_without_the_admin_chat_points_to_investigate(self):
        self.flood()
        ms.check(self.src, self.settings, {}, NOW, self.send)
        msg = [m for m in self.sent if "email bombing" in m][0]
        self.assertIn("investigate &lt;email&gt;", msg)


class BannedUserTest(TempState):
    """A ban that may have locked a real person out is the one ban worth a message."""

    def setUp(self):
        super().setUp()
        # 198.51.100.9 signed in during the last 8 days; 203.0.113.7 never did
        self.src.vectors.append(("198.51.100.9", [({}, 3)]))

    def ban(self, ts, jail, ip, action="Ban"):
        self.src.add("fail2ban", ts, f"2026-10-17 06:00:00,1 fail2ban.actions [1]: NOTICE  [{jail}] {action} {ip}", jail=jail)

    def check(self, now=NOW, state=None):
        state = {} if state is None else state
        ms.check(self.src, self.settings, state, now, self.send)
        return state

    def test_tripwire_ban_of_a_signed_in_ip(self):
        self.src.add("nginx_access", NOW - 2 * MIN, json.dumps(
            {"remote_addr": "198.51.100.9", "method": "GET", "uri": "/wp-login.php", "status": 404}, separators=(",", ":")))
        self.ban(NOW - MIN, "tripwire", "198.51.100.9")
        self.check()
        self.assertEqual(len(self.sent), 1)
        msg = self.sent[0]
        self.assertIn("Ban may have hit a real user", msg)
        self.assertIn("<code>198.51.100.9</code> · banned by tripwire", msg)
        self.assertIn("after <code>GET /wp-login.php 404</code>", msg)
        self.assertIn("sudo fail2ban-client set tripwire unbanip 198.51.100.9", msg)

    def test_other_bans_stay_quiet(self):
        self.ban(NOW - MIN, "tripwire", "203.0.113.7")            # nobody signed in from it
        self.ban(NOW - MIN, "sshd", "198.51.100.9")               # SSH, not the site
        self.ban(NOW - MIN, "manual", "198.51.100.9")             # you did it
        self.ban(NOW - MIN, "nginx-4xx", "198.51.100.9", "Restore Ban")  # fail2ban restarted
        self.check()
        self.assertEqual(self.sent, [])

    def test_one_message_per_ban(self):
        self.ban(NOW - MIN, "nginx-modsecurity", "198.51.100.9")
        state = self.check()
        state["bans_since"] = NOW - 5 * MIN   # overlapping window
        self.check(NOW + 1, state)
        self.assertEqual(len(self.sent), 1)


class SettingsTest(unittest.TestCase):
    def test_environment_wins_over_the_file(self):
        os.environ["LOKI_URL"] = "http://loki.test:3100"
        try:
            self.assertEqual(ms.settings()["loki"], "http://loki.test:3100")
        finally:
            del os.environ["LOKI_URL"]


if __name__ == "__main__":
    unittest.main()
