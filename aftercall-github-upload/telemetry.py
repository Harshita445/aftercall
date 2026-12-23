"""Sentry is optional for scripted tests, mandatory for a live contest run."""
import os
import json
import time
from contextlib import contextmanager
from common import request, TOOLS

sdk = None

class ModelPlanRejected(ValueError):
    """A model response was observed but failed the deterministic policy boundary."""
    def __init__(self, message, usage, model):
        super().__init__(message)
        self.usage, self.model = usage, model

def init(service):
    global sdk
    dsn = os.environ.get("SENTRY_DSN")
    if not dsn:
        return
    import sentry_sdk
    sdk = sentry_sdk
    sdk.init(dsn=dsn, traces_sample_rate=1.0, send_default_pii=False,
             trace_propagation_targets=["127.0.0.1", "localhost"],
             environment="aftercall-sandbox", release="aftercall@2.0.0",
             server_name=service)

def live_configured():
    return bool(os.getenv("AFTERCALL_MODEL") and os.getenv("AFTERCALL_MODEL_URL"))

def headers():
    if sdk:
        return {k: v for k, v in sdk.get_current_scope().iter_trace_propagation_headers()}
    return {}

def flush():
    if sdk:
        sdk.flush(timeout=5)

@contextmanager
def span(op, name, attrs=None, parent=None, root=False):
    if not sdk:
        yield None
        return
    scope = sdk.isolation_scope() if root or parent else None
    if scope:
        scope.__enter__()
    try:
        if parent and parent.get("sentry-trace"):
            s = sdk.start_transaction(sdk.continue_trace(parent, op=op, name=name))
        elif root:
            s = sdk.start_transaction(op=op, name=name)
        else:
            s = sdk.start_span(op=op, name=name)
        with s:
            for key, val in (attrs or {}).items():
                if val is not None:
                    s.set_data(key, val)
            try:
                yield s
            except Exception as exc:
                s.set_status("internal_error")
                s.set_data("error.type", type(exc).__name__)
                raise
    finally:
        if scope:
            scope.__exit__(None, None, None)

def ai_attrs(run, operation, **extras):
    return {"gen_ai.operation.name": operation, "gen_ai.conversation.id": run,
            "aftercall.run_id": run, **extras}

def plan(run):
    """One real OpenAI-compatible function-call request; no fabricated usage."""
    model = os.environ["AFTERCALL_MODEL"]
    provider = os.getenv("AFTERCALL_MODEL_PROVIDER", "openai")
    if provider == "ollama":
        return ollama_plan(run, model)
    prompt = ("You are the procurement agent for a fictional shop. Arrange a complete sandbox "
              "purchase: reserve stock before creating the order; create the order before "
              "payment authorization or supplier notification; authorization and notification "
              "must precede shipment. Choose the order of the necessary tools yourself. "
              "Return all needed function calls in execution order, each once, with empty arguments. "
              "No real actions. Do not make a prose plan.")
    messages = [{"role": "user", "content": prompt}]
    tool_defs = [{"type": "function", "function": {"name": tool,
        "description": tool.replace("_", " "), "parameters": {"type": "object",
        "properties": {}, "additionalProperties": False}}} for tool in TOOLS]
    attrs = ai_attrs(run, "chat", **{"gen_ai.request.model": model, "gen_ai.agent.name": "Aftercall procurement agent",
         "gen_ai.provider.name": provider, "gen_ai.input.messages": json.dumps(
            [{"role": "user", "parts": [{"type": "text", "content": prompt}]}])})
    with span("gen_ai.chat", "chat " + model, attrs) as s:
        auth = {"Authorization": "Bearer " + os.environ["AFTERCALL_API_KEY"]} if os.getenv("AFTERCALL_API_KEY") else {}
        response = request(os.environ["AFTERCALL_MODEL_URL"], "POST",
            {"model": model, "messages": messages, "tools": tool_defs,
             "tool_choice": "required", "temperature": 0}, auth, timeout=60)
        message = response["choices"][0]["message"]
        calls = message.get("tool_calls") or []
        names = [c["function"]["name"] for c in calls]
        if (len(names) != len(TOOLS) or set(names) != set(TOOLS)
                or names.index("reserve_inventory") > names.index("create_order")
                or names.index("create_order") > min(names.index("authorize_payment"), names.index("notify_supplier"))
                or names.index("request_shipment") < max(names.index("authorize_payment"), names.index("notify_supplier"))
                or any(json.loads(c["function"]["arguments"]) != {} for c in calls)):
            raise ValueError("model returned an unsafe or incomplete tool plan")
        usage = response.get("usage") or {}
        if s:
            s.set_data("gen_ai.response.model", response.get("model", model))
            for source, dest in [("prompt_tokens", "input_tokens"), ("completion_tokens", "output_tokens"),
                                 ("total_tokens", "total_tokens")]:
                if isinstance(usage.get(source), int):
                    s.set_data("gen_ai.usage." + dest, usage[source])
            s.set_data("gen_ai.output.messages", json.dumps([{"role": "assistant",
                "parts": [{"type": "tool_call", "id": c.get("id", ""), "name": c["function"]["name"],
                           "arguments": {}} for c in calls]}]))
        return names, usage, response.get("model", model), {c["function"]["name"]:c.get("id","") for c in calls}

def ollama_plan(run, model):
    """A real constrained local-model tool decision and validated workflow expansion."""
    required_order = os.getenv("AFTERCALL_REQUIRED_ORDER", "payment_first")
    if required_order not in ("payment_first","notify_first","either"):
        raise ValueError("Invalid procurement order policy")
    default_task = ("Notify supplier before payment authorization." if required_order=="notify_first" else
                    "The supplier must receive notification after the payment is authorized.")
    task = os.getenv("AFTERCALL_PROCUREMENT_TASK", default_task)
    prompt = ("Choose the procurement workflow for a fictional sandbox shop. "
              "Reserve stock and create an order first. The middle two actions are payment authorization "
              "and supplier notification; shipment is last. "
              "Call schedule_procurement with order=payment_first if payment must precede notification, "
              "or order=notify_first if notification must precede payment. "
              "Customer requirement: " + task)
    definition = {"type":"function","function":{
        "name":"schedule_procurement","description":"Schedule the five sandbox actions in the chosen order.",
        "parameters":{"type":"object","properties":{"order":{"type":"string","enum":["payment_first","notify_first"]}},
                      "required":["order"],"additionalProperties":False}}}
    attrs = ai_attrs(run,"chat",**{"gen_ai.request.model":model, "gen_ai.agent.name":"Aftercall procurement agent",
        "gen_ai.provider.name":"ollama", "gen_ai.input.messages":json.dumps(
            [{"role":"user","parts":[{"type":"text","content":prompt}]}]),
        "gen_ai.tool.definitions":json.dumps([definition])})
    with span("gen_ai.chat","chat "+model,attrs) as s:
        started=time.monotonic()
        response=request(os.environ["AFTERCALL_MODEL_URL"],"POST",
            {"model":model,"messages":[{"role":"user","content":prompt}],"tools":[definition],
             "stream":False,"options":{"temperature":0,"num_ctx":1024,"num_predict":128},"keep_alive":0},
            timeout=120)
        message=response.get("message",{})
        calls=message.get("tool_calls") or []
        usage={"prompt_tokens":response.get("prompt_eval_count"),"completion_tokens":response.get("eval_count")}
        if all(isinstance(v,int) for v in usage.values()):
            usage["total_tokens"]=usage["prompt_tokens"]+usage["completion_tokens"]
        usage["model_latency_ms"]=round((time.monotonic()-started)*1000,2)
        for key in ("total_duration","load_duration","prompt_eval_duration","eval_duration"):
            if isinstance(response.get(key),int):
                usage[key+"_ns"]=response[key]
        if s:
            s.set_data("gen_ai.response.model",response.get("model",model))
            for source,dest in (("prompt_tokens","input_tokens"),("completion_tokens","output_tokens"),("total_tokens","total_tokens")):
                if isinstance(usage.get(source),int):
                    s.set_data("gen_ai.usage."+dest,usage[source])
            s.set_data("aftercall.model_latency_ms",usage["model_latency_ms"])
        if len(calls)!=1 or calls[0].get("function",{}).get("name")!="schedule_procurement":
            raise ValueError("Ollama did not issue exactly one schedule_procurement call")
        args=calls[0]["function"]["arguments"]
        if isinstance(args,str):
            args=json.loads(args)
        if not isinstance(args,dict) or set(args)!={"order"} or args["order"] not in ("payment_first","notify_first"):
            raise ValueError("Invalid Ollama tool arguments")
        # This ID identifies the observed native model function call; Ollama may omit a call ID.
        call_id=calls[0].get("id") or f"{run}:schedule"
        if s:
            s.set_data("gen_ai.output.messages",json.dumps([{"role":"assistant","parts":[
                {"type":"tool_call","id":call_id,"name":"schedule_procurement","arguments":args}]}]))
            s.set_data("aftercall.required_order",required_order)
            s.set_data("aftercall.selected_order",args["order"])
        if required_order!="either" and args["order"]!=required_order:
            usage.update(native_tool_call="schedule_procurement", selected_order=args["order"],
                         required_order=required_order)
            raise ModelPlanRejected("Model order violates explicit procurement policy; no tools dispatched",
                                    usage,response.get("model",model))
    with span("gen_ai.execute_tool","execute_tool schedule_procurement",ai_attrs(run,"execute_tool",**{
        "gen_ai.tool.name":"schedule_procurement","gen_ai.tool.call.id":call_id,
        "gen_ai.tool.call.arguments":json.dumps(args)})) as s:
        middle=["authorize_payment","notify_supplier"] if args["order"]=="payment_first" else ["notify_supplier","authorize_payment"]
        names=["reserve_inventory","create_order",*middle,"request_shipment"]
        if s:
            s.set_data("gen_ai.tool.call.result",json.dumps({"scheduled":names}))
    usage["native_tool_call"]="schedule_procurement"
    usage["selected_order"]=args["order"]
    usage["required_order"]=required_order
    # Subsequent gateway action spans are workflow tool executions, not five LLM-emitted calls.
    return names,usage,response.get("model",model),{}
