"""SOAP adapter: session reuse and renewal, retries, idempotent submission."""
import hashlib, time, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

NS = "http://starrhealth.example/core/v1"
ENV = "http://schemas.xmlsoap.org/soap/envelope/"

class CoreFault(Exception):
    def __init__(self, code, detail=""):
        super().__init__(f"{code} {detail}".strip())
        self.code = code

def http_transport(url):
    def send(action, body: bytes) -> bytes:
        req = urllib.request.Request(url, body, {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": action})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.read()
        except urllib.error.HTTPError as e:   # SOAP faults usually arrive as HTTP 500
            return e.read()
    return send

def request_id(claim_id, decision, amount, revision=0):
    """Stable across retries and restarts; bump revision for an officer override."""
    key = f"{claim_id}|{decision.upper()}|{amount:.2f}|{revision}"
    return hashlib.sha256(key.encode()).hexdigest()[:32]

class CoreClient:
    """One instance per worker (not thread-safe)."""
    def __init__(self, transport, username, password, sleep=time.sleep, clock=time.monotonic):
        self.send, self.user, self.password = transport, username, password
        self.sleep, self.clock = sleep, clock
        self.token, self.born, self.calls = None, 0.0, 0

    def _post(self, op, fields):
        inner = "".join(f"<c:{k}>{escape(str(v))}</c:{k}>" for k, v in fields.items())
        xml = (f'<s:Envelope xmlns:s="{ENV}" xmlns:c="{NS}"><s:Body>'
               f'<c:{op}>{inner}</c:{op}></s:Body></s:Envelope>')
        raw = self.send(op, xml.encode())
        try:
            root = ET.fromstring(raw)
        except ET.ParseError:
            raise CoreFault("BAD_RESPONSE", raw[:200].decode(errors="replace"))
        values = {el.tag.split("}")[-1]: (el.text or "").strip() for el in root.iter() if not len(el)}
        if any(el.tag.split("}")[-1] == "Fault" for el in root.iter()):
            text = " ".join(values.values())
            for code in ("SESSION_EXPIRED", "POLICY_NOT_FOUND", "INVALID_REQUEST", "SYSTEM_BUSY"):
                if code in text:
                    raise CoreFault(code)
            raise CoreFault("UNKNOWN", text)
        return values

    def _login(self):
        r = self._post("Login", {"Username": self.user, "Password": self.password})
        self.token, self.born, self.calls = r["SessionToken"], self.clock(), 0

    def call(self, op, fields, attempts=4):
        for n in range(attempts):
            try:
                # renew early: limits are 5 minutes or 25 calls
                if not self.token or self.calls >= 24 or self.clock() - self.born > 270:
                    self._login()
                self.calls += 1
                return self._post(op, {"SessionToken": self.token, **fields})
            except CoreFault as e:
                if e.code == "SESSION_EXPIRED":
                    self.token = None
                elif e.code not in ("SYSTEM_BUSY", "BAD_RESPONSE") or n == attempts - 1:
                    raise
                else:
                    self.sleep(2 ** n)
            except OSError:                      # timeout / reset: safe, RequestId dedupes
                if n == attempts - 1:
                    raise
                self.sleep(2 ** n)
        raise CoreFault("RETRIES_EXHAUSTED", op)

    def get_policy(self, number):
        return self.call("GetPolicy", {"PolicyNumber": number})

    def get_status(self, claim_id):
        return self.call("GetClaimStatus", {"ClaimId": claim_id})

    def submit(self, claim_id, decision, amount, remarks, revision=0):
        return self.call("SubmitClaimDecision", {
            "ClaimId": claim_id, "Decision": decision.upper(), "PayableAmount": f"{amount:.2f}",
            "Remarks": remarks, "RequestId": request_id(claim_id, decision, amount, revision)})
