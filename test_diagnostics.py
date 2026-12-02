import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import unittest
from unittest.mock import patch
from urllib import error

import model
from test_pilot import app


class DiagnosticTests(unittest.TestCase):
    def test_pinned_public_root(self):
        pem = Path(model.__file__).with_name("gigachat-root.pem").read_text()
        self.assertEqual(hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest(),
                         "d26d2d0231b7c39f92cc738512ba54103519e4405d68b5bd703e9788ca8ecf31")
        ssl.create_default_context().load_verify_locations(cadata=pem)

    def test_request_after_successful_oauth(self):
        responses = [{"access_token":"fake","expires_at":4102444800000},
                     {"data":[{"id":"Embedding","type":"embedder"},{"id":"GigaChat-3-Ultra","type":"chat"}]},
                     {"choices":[{"message":{"content":'```json\n{"action":"recommend"}\n```'}}]}]
        with patch.object(model,"_cached",("",0)), patch.dict(os.environ,GIGACHAT_CREDENTIALS="Basic test"), patch.object(model,"request_json",side_effect=responses) as http:
            self.assertIn("GigaChat-3-Ultra", app.connection()["message"])
            self.assertIsNone(http.call_args_list[1].args[1])
            self.assertEqual(json.loads(http.call_args_list[2].args[1])["model"],"GigaChat-3-Ultra")
            url, body, headers = http.call_args_list[0].args
            self.assertTrue(url.endswith(":9443/api/v2/oauth"))
            self.assertIn(b"scope=",body)
            self.assertEqual(headers["Authorization"],"Basic test")
            self.assertEqual(http.call_args_list[1].args[2]["Authorization"],"Bearer fake")

    def test_network_failures_identify_stage(self):
        tls=ssl.SSLCertVerificationError(1,"certificate verify failed")
        tls.verify_message="untrusted issuer"
        for cause,tag in [(socket.gaierror(),"DNS"),(TimeoutError(),"TIMEOUT"),(tls,"TLS")]:
            with self.subTest(tag=tag), patch("model.request.build_opener") as opener:
                opener.return_value.open.side_effect=error.URLError(cause)
                with self.assertRaisesRegex(model.ModelFailure,"OAuth.*"+tag):
                    model.request_json("https://example.org/oauth",b"",{})

    def test_scenario_recommendations_and_outage(self):
        for case in [str(n)+v for n in range(1,5) for v in "AB"]:
            with self.subTest(case=case):
                r=app.simulate(app.Scenario(mode="replay",case=case))
                self.assertTrue(r["passed"])
                self.assertEqual(r["conclusion"],"review" if case.startswith("3") else "recommend")
        with patch.object(model,"propose",side_effect=model.ModelFailure("OAuth · DNS")):
            r=app.simulate(app.Scenario(mode="gigachat",case="2B"))
            self.assertEqual((r["conclusion"],r["cost"],r["passed"]),("error",None,False))
            self.assertEqual(r["quotes"][0]["total"],81600)

    def test_404_tries_next_catalog_model(self):
        responses = [{"data":[{"id":"GigaChat-2","type":"chat"},{"id":"GigaChat-3-Ultra","type":"chat"}]},
                     model.NotFound("Генерация · HTTP 404"),
                     {"choices":[{"message":{"content":'{"action":"review"}'}}]}]
        with patch.dict(os.environ,GIGACHAT_MODEL=""), patch.object(model,"token",return_value="test"), patch.object(model,"request_json",side_effect=responses):
            self.assertEqual(model.propose({}),("review","GigaChat-3-Ultra"))

    def test_legacy_endpoint_when_catalog_is_404(self):
        responses = [model.NotFound("HTTP 404"),{"data":[{"id":"GigaChat","type":"chat"}]},
                     {"choices":[{"message":{"content":'{"action":"recommend"}'}}]}]
        with patch.dict(os.environ,GIGACHAT_MODEL=""),patch.object(model,"token",return_value="test"),patch.object(model,"request_json",side_effect=responses) as http:
            self.assertEqual(model.propose({}),("recommend","GigaChat"))
            self.assertEqual(http.call_args_list[2].args[0],model.API_BASES[1]+"/chat/completions")
