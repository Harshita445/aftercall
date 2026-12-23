"""Synthetic response fixtures exercise model contract only, not real inference."""
import os
import unittest
from unittest.mock import patch
import telemetry
from common import TOOLS

def response(names,args="{}"):
    return {"model":"test-fixture-only","choices":[{"message":{"tool_calls":[
        {"id":f"fixture-{i}","function":{"name":n,"arguments":args}} for i,n in enumerate(names)]}}],
        "usage":{"prompt_tokens":11,"completion_tokens":7}}

class ModelContract(unittest.TestCase):
    def test_supported_order(self):
        names=["reserve_inventory","create_order","notify_supplier","authorize_payment","request_shipment"]
        with patch.dict(os.environ,{"AFTERCALL_MODEL":"fixture","AFTERCALL_MODEL_URL":"http://fixture.invalid"}), patch("telemetry.request",return_value=response(names)):
            plan,usage,model,ids=telemetry.plan("unit-test")
        self.assertEqual(plan,names)
        self.assertEqual(model,"test-fixture-only")
        self.assertEqual(usage["prompt_tokens"],11)
        self.assertEqual(ids["notify_supplier"],"fixture-2")

    def test_reject_unsafe_or_incomplete(self):
        cases=[response(["arbitrary_shell"]),response(list(TOOLS),"{}"),
               response(list(reversed(TOOLS))),response(list(TOOLS),'{"amount":500}')]
        # Replace the otherwise valid fixture with a duplicate.
        cases[1]=response(["reserve_inventory"]*5)
        with patch.dict(os.environ,{"AFTERCALL_MODEL":"fixture","AFTERCALL_MODEL_URL":"http://fixture.invalid"}):
            for fixture in cases:
                with patch("telemetry.request",return_value=fixture), self.assertRaises(ValueError):
                    telemetry.plan("unit-test")

    def test_ollama_native_plan_and_policy(self):
        fixture={"model":"fixture","message":{"tool_calls":[{"function":{"name":"schedule_procurement",
                 "arguments":{"order":"notify_first"}}}]},"prompt_eval_count":12,"eval_count":6}
        env={"AFTERCALL_MODEL":"fixture","AFTERCALL_MODEL_URL":"http://fixture.invalid","AFTERCALL_MODEL_PROVIDER":"ollama",
             "AFTERCALL_REQUIRED_ORDER":"notify_first"}
        with patch.dict(os.environ,env),patch("telemetry.request",return_value=fixture):
            plan,usage,_,ids=telemetry.plan("test")
            self.assertEqual(plan[2],"notify_supplier")
            self.assertEqual(usage["total_tokens"],18)
            self.assertEqual(ids,{})
        with patch.dict(os.environ,{**env,"AFTERCALL_REQUIRED_ORDER":"payment_first"}),patch("telemetry.request",return_value=fixture):
            with self.assertRaises(telemetry.ModelPlanRejected) as cm:
                telemetry.plan("test")
            self.assertEqual(cm.exception.usage["selected_order"],"notify_first")
