import unittest
from decimal import Decimal as D
from app.core_adapter import CoreClient, request_id

def ok(body):
    return f'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>{body}</s:Body></s:Envelope>'.encode()

def fault(code):
    return ok(f"<s:Fault><faultstring>{code}</faultstring></s:Fault>")

class Fake:
    def __init__(self, *script):
        self.script, self.sent = list(script), []
    def __call__(self, action, body):
        self.sent.append((action, body))
        if action == "Login":
            return ok("<r><SessionToken>t</SessionToken></r>")
        step = self.script.pop(0) if self.script else ok("<r><Status>OK</Status></r>")
        if isinstance(step, Exception):
            raise step
        return step

def client(f):
    return CoreClient(f, "u", "p", sleep=lambda s: None)

class Adapter(unittest.TestCase):
    def test_recovers_and_keeps_request_id(self):
        f = Fake(fault("SESSION_EXPIRED"), fault("SYSTEM_BUSY"), TimeoutError())
        self.assertEqual(client(f).submit("C1", "partial", D(10), "a & b")["Status"], "OK")
        bodies = [b for a, b in f.sent if a == "SubmitClaimDecision"]
        rid = request_id("C1", "partial", D(10)).encode()
        self.assertEqual(len(bodies), 4)
        self.assertTrue(all(rid in b for b in bodies))

    def test_renews_before_call_limit(self):
        f = Fake()
        c = client(f)
        for _ in range(30):
            c.get_status("C1")
        self.assertEqual(sum(a == "Login" for a, _ in f.sent), 2)

if __name__ == "__main__":
    unittest.main()
