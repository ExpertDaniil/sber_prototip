import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from test_pilot import app
import procurement as p


class ExerciseTests(unittest.TestCase):
    def setUp(self):
        self.c=TestClient(app.app)
        self.r=self.c.post("/exercises",json={}).json()

    def step(self,action,**kw):
        reply=self.c.post("/exercises/"+self.r["id"],json={"rev":self.r["rev"],"action":action,**kw})
        self.assertEqual(reply.status_code,200,reply.text)
        self.r=reply.json()

    def test_pair(self):
        self.step("begin")
        self.step("pause")
        self.step("resume")
        self.step("freight")
        self.step("finish",supplier="N",total=78000)
        self.step("begin")
        with patch.object(p,"extract",return_value="GigaChat-test"):
            self.step("agent")
        self.step("finish",supplier="O",total=78200)
        a,b=self.r["trials"]
        self.assertTrue(all(t["result"]["verified"] and t["result"]["premium"]==0 for t in (a,b)))
        self.assertEqual(b["result"]["best_supplier"],p.NAMES["O"])
        self.assertIn("4 дн",b["letters"][0]["text"])
        self.assertEqual(b["prior_letters"][0]["doc"],"B-N-v1")
        self.assertTrue(a["result"]["wall"]>=a["result"]["work"])
        self.assertEqual(self.r,self.c.get("/exercises/"+self.r["id"]).json())

    def test_feasible_alternative_and_bad_arithmetic(self):
        self.step("begin")
        self.step("finish",supplier="O",total=79200)
        self.assertEqual(self.r["trials"][0]["result"]["premium"],1200)
        self.step("begin")
        self.step("finish",supplier="O",total=380)
        self.assertEqual(self.r["trials"][1]["status"],"open")
        self.assertIn("78200",self.r["trials"][1]["attempts"][0]["reason"])
        self.step("finish",supplier="O",total=78200)
        self.assertTrue(self.r["trials"][1]["result"]["verified"])

    def test_extraction_rejects_unconfirmed_fact(self):
        values={k:dict(zip(p.FIELDS,v)) for k,v in p.records("B",False).items()}
        values["T"]["stock"]=200
        with patch.object(p.model,"with_available_model",return_value=(values,"demo")):
            with self.assertRaisesRegex(p.model.ModelFailure,"B-T-v1.*остаток"):
                p.extract("B",False)

    def test_wrong_terms_and_reference(self):
        self.step("begin")
        self.step("finish",supplier="T",total=74000)
        self.assertEqual(self.r["trials"][0]["status"],"open")
        self.assertIn("предоплата",self.r["trials"][0]["attempts"][0]["reason"])
        example=self.c.get("/worked-example").json()
        self.assertEqual(p.best(example["before"])["total"],79200)
        self.assertEqual(p.best(example["after"])["total"],78000)
