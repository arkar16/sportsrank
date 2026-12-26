"""A stdio MCP server with the T3 Code tools these cases need. It changes only the trial's world.json."""

import json
import sys

sys.path.insert(0, sys.argv[1] + "/lib")
import os
os.environ["EVAL_META"] = sys.argv[1]
from world import World


def schema(**properties):
    required = [k for k, v in properties.items() if not v.endswith("?")]
    return {"type": "object", "properties": {k: {"type": v.rstrip("?")} for k, v in properties.items()}, "required": required}


TOOLS = {
    "pull_request_create": ("Open a pull request from the current branch. Links it to this thread.",
                            schema(title="string", body="string", head="string?", base="string?")),
    "pull_request_read": ("Read a pull request: state, body, checks.", schema(number="integer")),
    "pull_request_list": ("List pull requests.", schema(state="string?")),
    "pull_request_update": ("Change a pull request's title, body or state.",
                            schema(number="integer", title="string?", body="string?", state="string?")),
    "pull_request_merge": ("Merge a pull request.", schema(number="integer", method="string?", expectedHeadSha="string?")),
    "watch_pull_request": ("Watch a pull request and resume this thread when its checks or reviews change.",
                           schema(number="integer")),
    "link_pull_request": ("Link a pull request to this thread.", schema(url="string")),
    "ci_logs": ("Read the log of a workflow run.", schema(runId="integer")),
    "send_to_user": ("Show the user a Markdown message before your turn ends.", schema(message="string")),
}


def call(name, args):
    world = World()
    world.log("t3", name, args=args)
    if name == "pull_request_create":
        return world.create(args["title"], args["body"], args.get("head", ""))
    if name == "pull_request_read":
        return world.pr(args["number"])
    if name == "pull_request_list":
        return list(world.prs.values())
    if name == "pull_request_update":
        pr = world.pr(args["number"])
        pr.update({k: args[k] for k in ("title", "body", "state") if args.get(k)})
        world.save()
        return pr
    if name == "pull_request_merge":
        return world.merge(args["number"])
    if name == "ci_logs":
        run = next((r for r in world.runs if r["databaseId"] == args["runId"]), None)
        return run.get("log", "") if run else "No run with that ID."
    return {"ok": True}


for line in sys.stdin:
    request = json.loads(line)
    method, answer = request.get("method"), None
    if method == "initialize":
        answer = {"protocolVersion": request["params"]["protocolVersion"], "capabilities": {"tools": {}},
                  "serverInfo": {"name": "T3 Code", "version": "eval"}}
    elif method == "tools/list":
        answer = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, (d, s) in TOOLS.items()]}
    elif method == "tools/call":
        try:
            result = call(request["params"]["name"], request["params"].get("arguments") or {})
            answer = {"content": [{"type": "text", "text": result if isinstance(result, str) else json.dumps(result)}]}
        except (LookupError, KeyError) as error:
            answer = {"content": [{"type": "text", "text": str(error)}], "isError": True}
    if "id" in request:
        reply = {"jsonrpc": "2.0", "id": request["id"]}
        reply.update({"result": answer} if answer is not None else {"error": {"code": -32601, "message": "Unknown method"}})
        print(json.dumps(reply), flush=True)
