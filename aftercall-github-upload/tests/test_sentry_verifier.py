"""Fixture tests for the ingestion-check logic; no fabricated remote success."""
import unittest
from verify_sentry import inspect_conversation

class SentryVerifierContract(unittest.TestCase):
    def test_exact_trace_and_tokens_required(self):
        trace="a"*32
        data={"conversationId":"fixture","stats":{"llmCalls":1,"toolCalls":5,"totalTokens":255},
              "spans":[{"trace":trace,"span.op":"gen_ai.chat"},{"trace":trace,"span.op":"gen_ai.execute_tool"}]}
        self.assertTrue(inspect_conversation(data,trace,{"total_tokens":255})["verified"])
        self.assertFalse(inspect_conversation(data,trace,{"total_tokens":254})["verified"])
        self.assertFalse(inspect_conversation(data,"b"*32,{"total_tokens":255})["verified"])
    def test_matching_conversation_and_token_split(self):
        trace="a"*32
        spans=[{"trace":trace,"span.op":op} for op in ("gen_ai.chat","gen_ai.execute_tool")]
        stats={"llmCalls":1,"toolCalls":5,"totalTokens":255,"inputTokens":233,"outputTokens":22}
        data={"conversationId":"expected","stats":stats,"spans":spans}
        usage={"total_tokens":255,"prompt_tokens":233,"completion_tokens":22}
        self.assertTrue(inspect_conversation(data,trace,usage,run_id="expected")["verified"])
        self.assertFalse(inspect_conversation(data,trace,usage,run_id="other")["verified"])
        self.assertFalse(inspect_conversation(data,trace,{**usage,"prompt_tokens":234,"completion_tokens":21},run_id="expected")["verified"])

    def test_missing_remote_data_is_not_verified(self):
        self.assertFalse(inspect_conversation({"spans":[],"stats":{}}, "a"*32, {"total_tokens":255})["verified"])
