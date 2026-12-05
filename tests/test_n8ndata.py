import json

from app.etl import strip_nodes
from app.n8ndata import Flat, categorize, fingerprint, node_stats, reduce_nodes, summarize_error, trace

# Trimmed from a payload written by n8n 3.4.4 itself (execution_data.data, flatted JSON).
REAL = json.dumps([
    {"version": 1, "startData": "1", "resultData": "2", "executionData": "3"}, {},
    {"error": "4", "runData": "5", "lastNodeExecuted": "6"}, {},
    {"name": "7", "timestamp": 1796383564632, "node": "8", "messages": "9", "httpCode": "10", "message": "11", "stack": "12"},
    {"Manuel Tetik": "13", "CRM Sorgula": "14"}, "CRM Sorgula", "NodeApiError",
    {"parameters": "15", "id": "16", "name": "6", "type": "17", "typeVersion": 4.2},
    ["18"], "ECONNREFUSED", "The service refused the connection - perhaps it is offline", "NodeApiError: stack…",
    ["19"], ["20"], {"url": "21"}, "3222", "n8n-nodes-base.httpRequest", "connect ECONNREFUSED 127.0.0.1:9",
    {"startTime": 1796383564601, "executionTime": 1, "executionStatus": "22", "data": "23"},
    {"startTime": 1796383564603, "executionTime": 43, "executionStatus": "24", "error": "4"},
    "http://127.0.0.1:9/musteri?api_key=SUPERSECRETKEY123456", "success", {"main": "25"}, "error", ["26"], ["27"],
    {"json": "28"}, {}])


def test_real_payload_error_summary():
    e = summarize_error(REAL, "error")
    assert e["message"] == "The service refused the connection - perhaps it is offline"
    assert e["node_name"] == "CRM Sorgula" and e["node_type"] == "n8n-nodes-base.httpRequest"
    assert e["error_name"] == "NodeApiError" and e["http_code"] == "ECONNREFUSED" and e["category"] == "network"


def test_real_payload_trace_never_touches_parameters():
    t = trace(REAL)
    assert [(n["node"], n["status"], n["duration_ms"], n["items"]) for n in t["nodes"]] == \
        [("Manuel Tetik", "success", 1, 1), ("CRM Sorgula", "error", 43, 0)]
    assert "SUPERSECRETKEY" not in json.dumps(t)


def test_fingerprint_ignores_volatile_parts():
    a = fingerprint("Timeout after 3000 ms calling https://erp/x/1 id 9f86d081884c7d65", "t", "E")
    b = fingerprint("Timeout after 5210 ms calling https://erp/y/22 id 0000d081884c7d65", "t", "E")
    assert a == b != fingerprint("Timeout after 3000 ms", "other", "E")


def test_categories():
    assert categorize("Authorization failed", "401") == "authentication"
    assert categorize("too many requests", "429") == "rate limit"
    assert categorize("The connection timed out") == "timeout"
    assert categorize("x is not defined") == "code"
    assert categorize(None) == "unknown" and categorize("whatever", status="canceled") == "canceled"


def test_broken_payloads_do_not_raise():
    assert summarize_error("not json", "error")["category"]
    assert summarize_error(None, "crashed")["message"] is None
    assert trace(None)["nodes"] == [] and Flat("[]").root is None


def test_node_reduction_drops_parameters():
    nodes = [{"name": "A", "type": "n8n-nodes-base.webhook", "parameters": {"secret": "S3CR3T"}},
             {"name": "B", "type": "n8n-nodes-base.postgres", "parameters": {"query": "select 1"}, "disabled": True,
              "credentials": {"postgres": {"id": "7", "name": "ERP"}}}]
    red = reduce_nodes(nodes)
    assert red[0]["trigger"] and red[1]["creds"] == [{"type": "postgres", "id": "7", "name": "ERP"}] and red[1]["disabled"]
    stripped = strip_nodes(nodes)
    assert "S3CR3T" not in stripped and "select 1" not in stripped
    assert reduce_nodes(stripped) == red  # the replica round-trips to the same inventory


def test_node_stats_reads_timings_and_token_counters_only():
    payload = {"resultData": {"runData": {
        "Webhook": [{"executionTime": 3, "executionStatus": "success", "data": {"main": [[{"json": {"secret": "s3cr3t"}}]]}}],
        "Model": [
            {"executionTime": 900, "data": {"ai_languageModel": [[{"json": {
                "response": {"text": "confidential answer"},
                "tokenUsage": {"promptTokens": 100, "completionTokens": 40, "totalTokens": 140}}}]]}},
            {"executionTime": 300, "data": {"ai_languageModel": [[{"json": {
                "tokenUsageEstimate": {"promptTokens": 10, "completionTokens": 5}}}]]}}],
        "Write": [{"executionTime": 50, "executionStatus": "error", "error": {"message": "boom"}}],
    }}}
    stats = {n["node"]: n for n in node_stats(json.dumps(payload))}
    assert stats["Model"]["ms"] == 1200 and stats["Model"]["calls"] == 2 and stats["Model"]["tokens"] == 155
    assert stats["Model"]["prompt"] == 110 and stats["Model"]["completion"] == 45
    assert stats["Write"]["failed"] == 1 and stats["Webhook"]["tokens"] == 0
    assert "confidential" not in json.dumps(stats) and "s3cr3t" not in json.dumps(stats)
    assert node_stats(REAL)[1]["failed"] == 1 and node_stats(None) == [] and node_stats("not json") == []
