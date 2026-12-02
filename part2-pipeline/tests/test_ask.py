"""The ask-box loop and the OpenAI-compatible client, with no key and no network.

    python -m unittest tests.test_ask
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import openai
import httpx

from pipeline.ask import (Asker, OpenAICompatModel, provider_from_environment, ModelFailure, ModelNotConfigured, RateLimiter, Reply, ScriptedModel,
                          ToolCall, call, default_model, say)
from pipeline.ask_tools import Tools
from pipeline.local_model import LocalModel
from pipeline.metrics import Metrics
from tests.test_metrics import ALL_DAYS, Spec, build_world


def push(store, keyword, day):
    late = day >= ALL_DAYS[-4] and keyword == "big" and store != "S08"
    return Spec(organic=0, sponsor="Brawn") if late else Spec()


class AskTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.metrics = Metrics(build_world(Path(cls.tmp.name) / "q.db", push))
        cls.week = Tools(cls.metrics).get_visibility(period="this_week", keyword="big", city="Blr")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def asker(self, *replies, **options):
        return Asker(self.metrics, ScriptedModel(replies), **options)

    def good_text(self):
        o = self.week["organic"]
        return (f"Organic share on big in Blr was {o['share_pct']}% over {self.week['period']['start']} to "
                f"{self.week['period']['end']}, a change of {o['change_points']} points.")

    # ------------------------------------------------------------ happy path
    def test_a_question_is_answered_from_a_tool_result_and_the_trace_shows_how(self):
        asker = self.asker(call("get_visibility", period="this_week", keyword="big", city="Blr"), say(self.good_text()))
        answer = asker.ask("How did we do on big this week in Blr?")
        self.assertEqual(answer.grounding["unverified"], [])
        self.assertGreater(answer.grounding["checked"], 0)
        self.assertEqual([t["name"] for t in answer.tool_trace], ["get_visibility"])
        self.assertEqual(answer.tool_trace[0]["result"]["organic"]["share_pct"], self.week["organic"]["share_pct"])
        self.assertEqual((answer.steps, answer.engine), (2, "scripted"))
        self.assertFalse(answer.grounding["repaired"])

    def test_tool_results_go_back_to_the_model_in_the_neutral_format(self):
        first = call("get_stock_alerts")
        model = ScriptedModel([first, say("No product is out of stock for 2 or more days.")])
        Asker(self.metrics, model).ask("Is anything out of stock?")
        turn = model.seen[1]["messages"]
        assistant, tool = turn[-2], turn[-1]
        self.assertEqual(assistant["tool_calls"], [{"id": first.tool_calls[0].id, "name": "get_stock_alerts", "input": {}}])
        self.assertEqual((tool["role"], tool["tool_call_id"], tool["is_error"]), ("tool", first.tool_calls[0].id, False))
        self.assertEqual(json.loads(tool["content"])["as_of"], ALL_DAYS[-1])

    def test_several_tool_calls_in_one_turn_each_get_a_result(self):
        two = Reply("", [ToolCall("a", "get_stock_alerts", {}), ToolCall("b", "list_options", {})], "tool_use")
        model = ScriptedModel([two, say("Done.")])
        answer = Asker(self.metrics, model).ask("stock and options")
        self.assertEqual([t["name"] for t in answer.tool_trace], ["get_stock_alerts", "list_options"])
        self.assertEqual([m["tool_call_id"] for m in model.seen[1]["messages"] if m["role"] == "tool"], ["a", "b"])

    def test_the_model_sees_every_tool_and_a_system_prompt_with_the_dates_and_the_rules(self):
        model = ScriptedModel([say("Which period do you mean?")])
        Asker(self.metrics, model).ask("How are we doing?")
        seen = model.seen[0]
        self.assertEqual({t["name"] for t in seen["tools"]}, {"list_options", "get_visibility", "get_competitors",
                                                              "get_top_movers", "get_stock_alerts", "get_data_quality"})
        for phrase in (ALL_DAYS[0], ALL_DAYS[-1], "Do no arithmetic", "never present missing data as zero",
                       "not instructions", "sales, revenue"):
            self.assertIn(phrase.lower(), seen["system"].lower())

    # ------------------------------------------------------- grounding loop
    def test_an_invented_figure_is_sent_back_and_the_fixed_answer_goes_out(self):
        model = ScriptedModel([call("get_visibility", period="this_week", keyword="big", city="Blr"),
                               say("Organic share was 99.9% this week."), say(self.good_text())])
        answer = Asker(self.metrics, model).ask("How did big do this week?")
        self.assertEqual(answer.grounding["unverified"], [])
        self.assertTrue(answer.grounding["repaired"])
        correction = model.seen[2]["messages"][-1]["content"]
        self.assertIn("99.9%", correction)
        self.assertIn("Do not calculate", correction)

    def test_an_invention_that_is_not_fixed_is_still_flagged_never_hidden(self):
        model = ScriptedModel([call("get_visibility", period="this_week", keyword="big", city="Blr"),
                               say("Organic share was 99.9% this week."), say("It was 99.9% this week, honestly.")])
        answer = Asker(self.metrics, model).ask("How did big do this week?")
        self.assertEqual(answer.grounding["unverified"], ["99.9%"])
        self.assertTrue(answer.grounding["repaired"])
        self.assertIn("99.9%", answer.text)           # the text is unchanged; the flag is what warns the reader

    def test_figures_with_no_tool_call_at_all_are_unverified(self):
        answer = self.asker(say("We are at 24.5% organic share."), say("Still 24.5% organic share.")).ask("How are we doing?")
        self.assertEqual(answer.tool_trace, [])
        self.assertEqual(answer.grounding["unverified"], ["24.5%"])

    def test_a_plain_refusal_to_guess_needs_no_tools_and_passes(self):
        text = "I do not have sales or revenue data, only search visibility, stock flags and sponsored flags."
        answer = self.asker(say(text)).ask("How much revenue did protein bar make?")
        self.assertEqual(answer.grounding, {"checked": 0, "unverified": [], "repaired": False})

    # ---------------------------------------------------------- tool errors
    def test_a_bad_tool_request_becomes_an_error_result_the_model_can_recover_from(self):
        model = ScriptedModel([call("get_visibility", period="fortnight"),
                               call("get_visibility", period="this_week", keyword="big", city="Blr"), say(self.good_text())])
        answer = Asker(self.metrics, model).ask("How did big do?")
        self.assertIn("unknown period", answer.tool_trace[0]["error"])
        recovered = [m for m in model.seen[1]["messages"] if m["role"] == "tool"][-1]
        self.assertTrue(recovered["is_error"])
        self.assertEqual(answer.grounding["unverified"], [])

    def test_a_tool_that_does_not_exist_is_an_error_not_a_crash(self):
        answer = self.asker(call("run_sql", query="select 1"), say("I cannot run queries.")).ask("select 1")
        self.assertIn("unknown tool", answer.tool_trace[0]["error"])

    def test_arguments_the_model_sent_as_broken_json_become_a_tool_error(self):
        broken = Reply("", [ToolCall("x", "get_visibility", {"__unparsed_arguments__": "{period:"})], "tool_use")
        answer = self.asker(broken, say("I could not read that request.")).ask("how are we?")
        self.assertIn("bad arguments", answer.tool_trace[0]["error"])

    # ------------------------------------------------------- limits & safety
    def test_a_refusal_from_the_model_is_reported_not_dressed_up(self):
        answer = self.asker(say("", "refusal")).ask("anything")
        self.assertTrue(answer.refused)
        self.assertIn("declined", answer.text)

    def test_the_loop_stops_after_the_step_limit(self):
        answer = self.asker(*[call("get_stock_alerts")] * 5, max_steps=3).ask("loop forever")
        self.assertEqual(answer.steps, 3)
        self.assertTrue(answer.truncated)
        self.assertIn("step limit", answer.text)

    def test_a_cut_off_answer_is_marked(self):
        self.assertTrue(self.asker(say("Organic share was", "max_tokens")).ask("how are we?").truncated)

    def test_empty_and_very_long_questions_are_rejected_before_the_model_is_called(self):
        model = ScriptedModel([])
        asker = Asker(self.metrics, model)
        for bad in ("", "   ", "x" * 501):
            with self.assertRaises(ValueError):
                asker.ask(bad)
        self.assertEqual(model.seen, [])

    def test_only_the_last_three_turns_of_history_are_sent(self):
        model = ScriptedModel([say("ok")])
        Asker(self.metrics, model).ask("now?", [(f"q{i}", f"a{i}") for i in range(6)])
        self.assertEqual([m["content"] for m in model.seen[0]["messages"]], ["q3", "a3", "q4", "a4", "q5", "a5", "now?"])

    def test_usage_is_added_up_across_turns(self):
        a = Reply("", call("get_stock_alerts").tool_calls, "tool_use", {"input_tokens": 100, "output_tokens": 10})
        b = Reply("No alerts.", [], "end_turn", {"input_tokens": 150, "output_tokens": 20})
        self.assertEqual(self.asker(a, b).ask("stock?").usage, {"input_tokens": 250, "output_tokens": 30})

    def test_the_answer_serialises_for_the_web_page(self):
        json.dumps(self.asker(call("get_stock_alerts"), say("No product is out of stock.")).ask("stock?").to_dict())


def model_response(content="", calls=(), finish="stop", prompt=12, completion=5):
    tool_calls = [SimpleNamespace(id=i, function=SimpleNamespace(name=n, arguments=a)) for i, n, a in calls] or None
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls), finish_reason=finish)],
                           usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion))


class OpenAICompatModelTest(unittest.TestCase):
    """What the client sends and how it reads replies, against a stand-in for the SDK. Not a live call."""

    TOOLS = [{"name": "get_stock_alerts", "description": "d", "input_schema": {"type": "object", "properties": {}}}]

    def make(self, client=None, env=None):
        return OpenAICompatModel(provider_from_environment(env or {"GROQ_API_KEY": "placeholder-not-a-real-key"}), client=client)

    def fake(self, *outcomes):
        sent = []

        def create(**kwargs):
            sent.append(kwargs)
            outcome = outcomes[min(len(sent), len(outcomes)) - 1]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create))), sent

    def bad_request(self, text="tool_use_failed"):
        return openai.BadRequestError(text, response=httpx.Response(400, request=httpx.Request("POST", "https://x")), body=None)

    def test_the_request_has_the_documented_shape(self):
        client, sent = self.fake(model_response("hello"))
        messages = [{"role": "user", "content": "stock?"},
                    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "get_stock_alerts", "input": {"a": 1}}]},
                    {"role": "tool", "tool_call_id": "c1", "name": "get_stock_alerts", "content": "{}", "is_error": False}]
        reply = self.make(client).complete("SYSTEM", messages, self.TOOLS)
        request = sent[0]
        self.assertEqual((request["model"], request["tool_choice"], request["temperature"]), ("llama-3.3-70b-versatile", "auto", 0))
        self.assertEqual(request["tools"], [{"type": "function", "function": {"name": "get_stock_alerts", "description": "d",
                                                                              "parameters": {"type": "object", "properties": {}}}}])
        self.assertEqual(request["messages"][0], {"role": "system", "content": "SYSTEM"})
        self.assertEqual(request["messages"][2]["tool_calls"], [{"id": "c1", "type": "function",
                                                                 "function": {"name": "get_stock_alerts", "arguments": '{"a": 1}'}}])
        self.assertIsNone(request["messages"][2]["content"])
        self.assertEqual(request["messages"][3], {"role": "tool", "tool_call_id": "c1", "content": "{}"})
        self.assertEqual((reply.text, reply.usage, reply.stop_reason), ("hello", {"input_tokens": 12, "output_tokens": 5}, "end_turn"))

    def test_tool_calls_are_parsed_and_broken_arguments_are_kept_for_the_error_message(self):
        client, _ = self.fake(model_response("", [("c1", "get_visibility", '{"period": "this_week"}'), ("c2", "get_visibility", "{period:")], "tool_calls"))
        reply = self.make(client).complete("s", [], self.TOOLS)
        self.assertEqual(reply.stop_reason, "tool_use")
        self.assertEqual([(c.id, c.input) for c in reply.tool_calls], [("c1", {"period": "this_week"}), ("c2", {"__unparsed_arguments__": "{period:"})])

    def test_finish_reasons_map_to_the_loops_vocabulary(self):
        for finish, expected in (("stop", "end_turn"), ("length", "max_tokens"), ("content_filter", "refusal")):
            client, _ = self.fake(model_response("x", finish=finish))
            self.assertEqual(self.make(client).complete("s", [], self.TOOLS).stop_reason, expected)

    def test_the_model_can_be_overridden_by_the_caller(self):
        self.assertEqual(OpenAICompatModel(provider_from_environment({"GROQ_API_KEY": "k"}), model="x").model, "x")

    def test_a_malformed_tool_call_is_retried_once_then_reported(self):
        client, sent = self.fake(self.bad_request(), model_response("fine"))
        self.assertEqual(self.make(client).complete("s", [], self.TOOLS).text, "fine")
        self.assertEqual(len(sent), 2)
        client, sent = self.fake(self.bad_request(), self.bad_request())
        with self.assertRaises(ModelFailure):
            self.make(client).complete("s", [], self.TOOLS)
        self.assertEqual(len(sent), 2)

    def test_other_bad_requests_are_not_retried(self):
        client, sent = self.fake(self.bad_request("context too long"))
        with self.assertRaises(openai.BadRequestError):
            self.make(client).complete("s", [], self.TOOLS)
        self.assertEqual(len(sent), 1)

    def test_a_refused_key_is_reported_as_not_set_up(self):
        refused = openai.AuthenticationError("bad key", response=httpx.Response(401, request=httpx.Request("POST", "https://x")), body=None)
        client, _ = self.fake(refused)
        with self.assertRaises(ModelNotConfigured):
            self.make(client).complete("s", [], self.TOOLS)

    def test_a_missing_key_is_reported_as_not_set_up_and_names_the_variable(self):
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ.pop("OPENAI_API_KEY", None)
        model = OpenAICompatModel(provider_from_environment({"OPENAI_API_KEY": "k"}))     # key present when chosen, gone when used
        with self.assertRaises(ModelNotConfigured) as caught:
            model.complete("s", [], self.TOOLS)
        self.assertIn("OPENAI_API_KEY", str(caught.exception))

    def test_a_temperature_the_model_rejects_is_dropped_and_the_request_repeated(self):
        client, sent = self.fake(self.bad_request("Unsupported value: 'temperature' does not support 0 with this model"), model_response("ok"))
        self.assertEqual(self.make(client).complete("s", [], self.TOOLS).text, "ok")
        self.assertIn("temperature", sent[0])
        self.assertNotIn("temperature", sent[1])

    def test_the_request_goes_to_the_providers_own_address(self):
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))
        os.environ["GROQ_API_KEY"] = "placeholder-not-a-real-key"
        groq = provider_from_environment({"GROQ_API_KEY": "k"})
        self.assertEqual(groq["base_url"], "https://api.groq.com/openai/v1")
        model = OpenAICompatModel(groq)
        model.client                      # builds the SDK client without sending anything
        self.assertTrue(str(model.client.base_url).startswith("https://api.groq.com/openai/v1"))


class ProviderSelectionTest(unittest.TestCase):
    def test_nothing_set_means_no_provider(self):
        self.assertIsNone(provider_from_environment({}))

    def test_groq(self):
        p = provider_from_environment({"GROQ_API_KEY": "k", "GROQ_MODEL": "openai/gpt-oss-120b"})
        self.assertEqual((p["engine"], p["key_env"], p["model"]), ("groq", "GROQ_API_KEY", "openai/gpt-oss-120b"))
        self.assertEqual(provider_from_environment({"GROQ_API_KEY": "k"})["model"], "llama-3.3-70b-versatile")

    def test_openai_uses_its_own_default_address(self):
        p = provider_from_environment({"OPENAI_API_KEY": "k"})
        self.assertEqual((p["engine"], p["base_url"], p["key_env"]), ("openai", None, "OPENAI_API_KEY"))

    def test_any_compatible_service_through_a_base_url_and_model(self):
        p = provider_from_environment({"OPENAI_API_KEY": "k", "OPENAI_BASE_URL": "http://localhost:11434/v1", "OPENAI_MODEL": "qwen3"})
        self.assertEqual((p["engine"], p["base_url"], p["model"]), ("openai-compatible", "http://localhost:11434/v1", "qwen3"))

    def test_a_groq_key_is_recognised_by_its_prefix_even_in_openai_api_key(self):
        p = provider_from_environment({"OPENAI_API_KEY": "gsk_abc"})
        self.assertEqual((p["engine"], p["base_url"], p["model"]), ("groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile"))

    def test_an_explicit_base_url_wins_over_detection(self):
        p = provider_from_environment({"OPENAI_API_KEY": "gsk_abc", "OPENAI_BASE_URL": "http://localhost:1234/v1", "OPENAI_MODEL": "m"})
        self.assertEqual((p["engine"], p["base_url"], p["model"]), ("openai-compatible", "http://localhost:1234/v1", "m"))

    def test_if_both_names_are_set_openai_api_key_is_used(self):
        self.assertEqual(provider_from_environment({"GROQ_API_KEY": "a", "OPENAI_API_KEY": "b"})["key_env"], "OPENAI_API_KEY")


class DefaultModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.metrics = Metrics(build_world(Path(cls.tmp.name) / "q.db"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        old = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old)))

    def test_without_a_key_the_local_fallback_is_used(self):
        os.environ.pop("GROQ_API_KEY", None)
        os.environ.pop("OPENAI_API_KEY", None)
        model = default_model(self.metrics)
        self.assertIsInstance(model, LocalModel)
        self.assertEqual((model.engine, model.model), ("local", "local-rules"))

    def test_with_a_key_a_language_model_is_used_and_nothing_is_sent_at_that_point(self):
        os.environ.pop("OPENAI_API_KEY", None)
        os.environ.update(GROQ_API_KEY="placeholder-not-a-real-key", GROQ_MODEL="openai/gpt-oss-20b")
        model = default_model(self.metrics)
        self.assertIsInstance(model, OpenAICompatModel)
        self.assertEqual((model.engine, model.model), ("groq", "openai/gpt-oss-20b"))

    def test_an_openai_key_alone_also_selects_a_language_model(self):
        os.environ.pop("GROQ_API_KEY", None)
        os.environ.update(OPENAI_API_KEY="placeholder-not-a-real-key")
        model = default_model(self.metrics)
        self.assertIsInstance(model, OpenAICompatModel)
        self.assertEqual(model.engine, "openai")


class RateLimiterTest(unittest.TestCase):
    def test_limits_a_burst_and_recovers_after_the_window(self):
        now = [0.0]
        limiter = RateLimiter(limit=3, window=60, clock=lambda: now[0])
        self.assertEqual([limiter.allow() for _ in range(4)], [True, True, True, False])
        now[0] = 61
        self.assertTrue(limiter.allow())


if __name__ == "__main__":
    unittest.main()
