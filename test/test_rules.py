import unittest
from datetime import date
from decimal import Decimal as D
from app.rules import Claim, Line, Terms, adjudicate

NEW, OLD = date(2027, 1, 1), date(2026, 12, 31)

def claim(adm=NEW, dis=None, text="", network=True, lines=None):
    return Claim(adm, dis or date(2027, 1, 3), text, lines or (Line("Surgery", D(50000)),), network)

def terms(**kw):
    return Terms(**{"plan": "Base", "age": 40, "sum_insured_available": D(500000), **kw})

ROOM = (Line("Room", D(16000), "room", 2), Line("Surgeon", D(40000), proportionate=True),
        Line("Gloves", D(1000), "non_payable"))

class M7(unittest.TestCase):
    def test_brief_example_copay_capped(self):
        self.assertEqual(adjudicate(claim(network=False), terms(plan="Senior", age=65)).payable, D("35000"))

    def test_cutover(self):
        old = adjudicate(claim(adm=OLD, network=False), terms())
        new = adjudicate(claim(adm=NEW, network=False), terms())
        self.assertEqual((old.payable, old.rules_version), (D("50000"), "2026"))
        self.assertEqual((new.payable, new.rules_version), (D("42500"), "2027.1"))

    def test_smart_age_boundary(self):
        self.assertEqual(adjudicate(claim(network=False), terms(plan="Smart", age=60)).payable, D("42500"))
        self.assertEqual(adjudicate(claim(network=False), terms(plan="Smart", age=61)).payable, D("37500"))

    def test_daycare_detection(self):
        self.assertEqual(adjudicate(claim(dis=NEW), terms()).claim_type, "daycare")
        self.assertEqual(adjudicate(claim(text="Day-Care procedure"), terms()).claim_type, "daycare")
        self.assertEqual(adjudicate(claim(), terms()).claim_type, "inpatient")
        self.assertEqual(adjudicate(claim(adm=OLD, text="day care"), terms()).claim_type, "inpatient")

    def test_daycare_skips_room_rules_only(self):
        t = terms(room_cap_per_day=D(4000))
        self.assertEqual(adjudicate(claim(lines=ROOM), t).payable, D("28000"))
        self.assertEqual(adjudicate(claim(lines=ROOM, text="day care"), t).payable, D("56000"))

    def test_daycare_non_network_with_sublimit(self):
        r = adjudicate(claim(dis=NEW, network=False), terms(plan="Senior", age=70, sub_limit=D(40000)))
        self.assertEqual((r.claim_type, r.payable), ("daycare", D("28000")))

    def test_waiting_period_still_applies(self):
        r = adjudicate(claim(dis=NEW), terms(waiting_period_clause="cataract"))
        self.assertEqual((r.decision, r.payable), ("reject", D(0)))

    def test_unknown_network(self):
        self.assertEqual(adjudicate(claim(network=None), terms()).decision, "query")
        self.assertEqual(adjudicate(claim(adm=OLD, network=None), terms()).decision, "approve")

if __name__ == "__main__":
    unittest.main()
