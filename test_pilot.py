import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

tmp = TemporaryDirectory()
os.environ["PILOT_DB"] = str(Path(tmp.name)/"test.sqlite3")
import app


class PilotTests(unittest.TestCase):
    def begin(self, case="2A", mode="replay"):
        return app.start(app.Start(participant="P01", case=case, mode=mode))

    def step(self, r, name, **fields):
        return app.command(r["id"], app.Command(rev=r["rev"], action=name, **fields))

    def test_all_pairs(self):
        for case in [str(n)+v for n in range(1,5) for v in "AB"]:
            manual = self.step(self.begin(case,"manual"), "quote")
            if case[0] in "24":
                manual = self.step(manual, {"2":"cheaper","4":"refresh"}[case[0]])
            replay = self.step(self.begin(case), "agent")
            self.assertEqual(manual["quotes"], replay["quotes"])
            final = self.step(replay, "approve")
            self.assertEqual(final["status"], "open" if case[0]=="3" else "approved")

    def test_model_cannot_approve_bad_price(self):
        with patch.dict(os.environ,GIGACHAT_CREDENTIALS="test"), patch.object(app.model,"propose",return_value=("recommend","demo")):
            r = self.step(self.begin(mode="gigachat"),"agent")
        self.assertEqual((r["blocks"], r["status"], len(r["quotes"])), (1,"open",1))
        self.assertEqual(self.step(r,"approve")["blocks"],2)

    def test_model_workflow(self):
        with patch.dict(os.environ,GIGACHAT_CREDENTIALS="test"), patch.object(app.model,"propose",side_effect=[("cheaper","demo"),("recommend","demo")]):
            r=self.step(self.begin(mode="gigachat"),"agent")
        self.assertEqual([q["total"] for q in r["quotes"]],[82000,78000])
        self.assertEqual(self.step(r,"approve")["status"],"approved")

    def test_failure_logged_and_version_checked(self):
        with patch.dict(os.environ,GIGACHAT_CREDENTIALS="test"), patch.object(app.model,"propose",side_effect=app.model.ModelFailure("offline")):
            start=self.begin(mode="gigachat")
            r=self.step(start,"agent")
        self.assertEqual(r["model_errors"],1)
        with self.assertRaises(app.HTTPException):
            self.step(start,"quote")
        self.assertEqual(len(app.read_run(r["id"])["quotes"]),1)

if __name__ == "__main__":
    unittest.main()
