"""Scripted OpenAI-compatible server: fixes `return a - b` in calc.py."""
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

FIX = {"explanation": "add() subtracted.", "edits": [
    {"path": "calc.py", "find": "return a - b", "replace": "return a + b"}]}


def default_reply(system, user):
    if "investigator" in system:
        return "add() subtracts instead of adding; calc.py must change."
    if "code reviewer" in system:
        return '{"risk": "low", "concerns": "None."}'
    return "```json\n" + json.dumps(FIX) + "\n```"


def serve(port=0, reply=default_reply):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            content = reply(*(m["content"] for m in body["messages"]))
            data = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass
    return HTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    serve(int(sys.argv[1])).serve_forever()
